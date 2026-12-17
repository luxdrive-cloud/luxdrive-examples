// Uploads a file as a new document, downloads it again and checks that the bytes match.
//   dotnet run -- <projectId> <folderNodeId> <file>
//   LUXDRIVE_URL    the origin that serves /api/v1, e.g. https://app.luxdrive.cloud
//   LUXDRIVE_TOKEN  a personal access token (lxd_pat_...) with files.read, files.write and versions.write
using System.Security.Cryptography;
using LuxDrive.Sdk;
using LuxDrive.Sdk.Generated.Models;

if (args.Length != 3)
{
    Console.Error.WriteLine("usage: dotnet run -- <projectId> <folderNodeId> <file>   (the list-projects example prints the ids)");
    return 2;
}
var (projectId, folderNodeId, path) = (args[0], args[1], args[2]);

var client = LuxDriveClient.Create(
    new Uri(Environment.GetEnvironmentVariable("LUXDRIVE_URL")!),
    Environment.GetEnvironmentVariable("LUXDRIVE_TOKEN")!);

try
{
    var me = await client.Api.V1.Me.GetAsync(); // TenantId and UserId go into the request bodies below
    var bytes = await File.ReadAllBytesAsync(path);
    var name = Path.GetFileName(path);

    // 1. The document. Idempotency-Key: a retried request returns the first document instead of creating a second one.
    var document = await client.Api.V1.Documents.PostAsync(
        new CreateDocumentRequest { TenantId = me!.TenantId, ProjectId = projectId, NodeId = folderNodeId, Name = name, CreatedBy = me.UserId },
        c => c.Headers.Add("Idempotency-Key", Guid.NewGuid().ToString()));

    // 2. An upload session. Read PartSize and TotalParts back: the server may raise the part size. BaseVersionId is the
    //    version you started from (none for a new document); the commit fails with 412 if someone uploaded in between.
    var sha256 = Convert.ToHexString(SHA256.HashData(bytes)).ToLowerInvariant();
    var session = await client.Api.V1.Documents[document!.DocumentId!].UploadSessions.PostAsync(new CreateUploadSessionRequest
    {
        TenantId = me.TenantId, ProjectId = projectId, UserId = me.UserId, FileName = name, TotalSize = bytes.Length,
        PartSize = 8 * 1024 * 1024, ContentHashSha256 = sha256, MimeType = null, BaseVersionId = document.CurrentVersionId,
    });
    if (session!.Protocol != "http-chunk")
    {
        Console.Error.WriteLine($"This server stores files in S3 ({session.Protocol}); see \"Uploading a version\" in the developer guide.");
        return 1;
    }

    // 3. The parts: 1-based, raw bytes. A PUT is idempotent, so a part that failed is simply sent again.
    var partSize = session.PartSize!.Value;
    for (var partNo = 1; partNo <= session.TotalParts; partNo++)
    {
        var start = (partNo - 1) * partSize;
        using var chunk = new MemoryStream(bytes, start, Math.Min(partSize, bytes.Length - start));
        await client.Api.V1.UploadSessions[session.SessionId!].Chunks[partNo].PutAsync(chunk);
        Console.WriteLine($"part {partNo}/{session.TotalParts} sent");
    }

    // 4. The commit. A large file may still be committing when the request returns: the server then answers 202 with
    //    retryAfterSeconds and no version yet, and the SAME request, with the same Idempotency-Key, is repeated.
    var commitKey = Guid.NewGuid().ToString();
    CompleteUploadSessionResponse? version;
    while (true)
    {
        version = await client.Api.V1.UploadSessions[session.SessionId!].Complete.PostAsync(
            new CompleteUploadSessionRequest { ContentHashSha256 = sha256, BaseVersionId = document.CurrentVersionId },
            c => { c.QueryParameters.DocumentId = document.DocumentId; c.Headers.Add("Idempotency-Key", commitKey); });
        if (version?.VersionId is not null) break;
        var wait = version?.AdditionalData.TryGetValue("retryAfterSeconds", out var value) == true
            && int.TryParse(value?.ToString(), out var seconds) ? seconds : 2;
        await Task.Delay(TimeSpan.FromSeconds(wait));
    }
    Console.WriteLine($"uploaded {name} as version {version.VersionId} ({version.SizeBytes} bytes)");

    // 5. Download it again and compare.
    await using var content = await client.Api.V1.DocumentVersions[version.VersionId!].Content.GetAsync();
    using var copy = new MemoryStream();
    await content!.CopyToAsync(copy);
    var downloaded = Convert.ToHexString(SHA256.HashData(copy.ToArray())).ToLowerInvariant();
    if (downloaded != sha256)
    {
        Console.Error.WriteLine($"downloaded content differs: {downloaded} != {sha256}");
        return 1;
    }
    Console.WriteLine($"downloaded {copy.Length} bytes, SHA-256 matches");
}
catch (ApiProblem problem)
{
    // A non-2xx response throws ApiProblem with the stable error code.
    Console.Error.WriteLine($"{problem.ResponseStatusCode} {problem.Code}: {problem.Detail} (trace {problem.TraceId})");
    return 1;
}

return 0;
