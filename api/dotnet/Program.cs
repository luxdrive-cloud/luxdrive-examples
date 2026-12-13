// Lists the projects your token can see and the top level of each one.
//   LUXDRIVE_URL    the origin that serves /api/v1, e.g. https://app.luxdrive.cloud
//   LUXDRIVE_TOKEN  a personal access token (lxd_pat_...) with projects.read and content.read
using LuxDrive.Sdk;
using LuxDrive.Sdk.Generated.Models;

var client = LuxDriveClient.Create(
    new Uri(Environment.GetEnvironmentVariable("LUXDRIVE_URL")!),
    Environment.GetEnvironmentVariable("LUXDRIVE_TOKEN")!);

try
{
    foreach (var project in await client.Api.V1.Projects.GetAsync() ?? [])
    {
        Console.WriteLine($"\n{project.Name}");
        var root = await client.Api.V1.Projects[project.ProjectId!].Root.GetAsync();
        foreach (var child in await client.Api.V1.Nodes[root!.RootNodeId!].Children.GetAsync() ?? [])
        {
            Console.WriteLine($"  {(child.DocumentId is null ? "folder" : "file  ")} {child.Name}");
        }
    }
}
catch (ApiProblem problem)
{
    // A non-2xx response throws ApiProblem with the stable error code.
    Console.Error.WriteLine($"{problem.ResponseStatusCode} {problem.Code}: {problem.Detail} (trace {problem.TraceId})");
    return 1;
}

return 0;
