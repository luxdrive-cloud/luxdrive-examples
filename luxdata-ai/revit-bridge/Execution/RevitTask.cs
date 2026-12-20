using System.Collections.Concurrent;
using Autodesk.Revit.UI;

namespace BimTwin.RevitBridge.Execution;

/// <summary>
/// Marshals work from the socket threads onto Revit's UI thread.
///
/// This is the load-bearing piece of the whole bridge. Almost every Revit API
/// member must be touched from the thread that owns the Document; calling it
/// from a TCP handler thread either throws or corrupts state. The only
/// sanctioned route in is <see cref="ExternalEvent"/>, and
/// <see cref="ExternalEvent.Raise"/> is one of the very few API calls that is
/// safe to make from another thread.
///
/// Flow: socket thread enqueues a work item and raises the event, then awaits a
/// TaskCompletionSource. Revit calls <see cref="Execute"/> when it next goes
/// idle, which drains the queue on the correct thread and completes the tasks.
/// </summary>
public sealed class RevitTask : IExternalEventHandler
{
    private sealed record WorkItem(
        Func<UIApplication, object?> Work,
        TaskCompletionSource<object?> Completion);

    private static readonly ConcurrentQueue<WorkItem> Queue = new();
    private static ExternalEvent? _externalEvent;

    /// <summary>Must be called from OnStartup, which already runs on the UI thread.</summary>
    public static void Initialize()
    {
        _externalEvent ??= ExternalEvent.Create(new RevitTask());
    }

    public static void Shutdown()
    {
        _externalEvent?.Dispose();
        _externalEvent = null;
        // Fail anything still waiting rather than leaving sockets hanging.
        while (Queue.TryDequeue(out var item))
        {
            item.Completion.TrySetException(
                new InvalidOperationException("the Revit bridge is shutting down"));
        }
    }

    /// <summary>
    /// Run <paramref name="work"/> on Revit's UI thread and await its result.
    /// </summary>
    /// <param name="timeout">
    /// Revit only services external events when it is idle, so a modal dialog
    /// left open in the UI blocks every request. Without a timeout the client
    /// would wait the full two minutes with no explanation.
    /// </param>
    public static async Task<object?> Run(
        Func<UIApplication, object?> work,
        TimeSpan timeout)
    {
        if (_externalEvent is null)
        {
            throw new InvalidOperationException(
                "the Revit bridge was not initialised; is the add-in loaded?");
        }

        var completion = new TaskCompletionSource<object?>(
            TaskCreationOptions.RunContinuationsAsynchronously);
        Queue.Enqueue(new WorkItem(work, completion));
        _externalEvent.Raise();

        var finished = await Task.WhenAny(
            completion.Task,
            Task.Delay(timeout)).ConfigureAwait(false);

        if (finished != completion.Task)
        {
            throw new TimeoutException(
                $"Revit did not service the request within {timeout.TotalSeconds:0}s. " +
                "This usually means a dialog is open in Revit, or a long operation is " +
                "still running - external events only fire when Revit is idle.");
        }

        return await completion.Task.ConfigureAwait(false);
    }

    public void Execute(UIApplication app)
    {
        while (Queue.TryDequeue(out var item))
        {
            try
            {
                item.Completion.TrySetResult(item.Work(app));
            }
            catch (Exception ex)
            {
                // Never let a command's exception escape into Revit's event loop.
                item.Completion.TrySetException(ex);
            }
        }
    }

    public string GetName() => "BimTwin Revit Bridge";
}
