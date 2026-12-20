using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace BimTwin.RevitBridge.Export;

/// <summary>
/// What the export dialog remembers between runs, <b>per document</b>.
///
/// Stored under %APPDATA%\BimTwin\ and deliberately NOT beside the add-in DLL:
/// `install.ps1 -Uninstall` does `Remove-Item -Recurse` on the add-in folder, so
/// anything kept there is destroyed by a reinstall. Re-picking a dozen BIM
/// parameters after every upgrade would make the feature annoying enough to
/// stop using.
///
/// <para>
/// Keyed by document because this building is three .rvt files - architecture,
/// structure, MEP - and <see cref="BaseName"/> decides the output filenames
/// (`.fbx`, `.glb`, `.stamp.json`, `.extract.json`, `_ids.json`). One shared
/// record meant exporting the second model silently overwrote the first
/// model's artefacts, with no error and no warning: the filenames simply
/// matched. <see cref="ViewName"/> has the same problem in a quieter way - a
/// view name remembered from another document does not exist here.
/// </para>
///
/// <para>
/// The key is Project Information's UniqueId, which is one element per
/// document and therefore stable. Element UniqueId prefixes are not a
/// substitute - see the note in <c>RevitFacts.DocumentStamp</c>.
/// </para>
///
/// Loading never throws. A corrupt or half-written settings file is worth
/// exactly one thing - defaults - and should not stop somebody exporting.
/// </summary>
public sealed class ExportSettings
{
    public string? ViewName { get; set; }
    public string? OutputFolder { get; set; }
    public string? BaseName { get; set; }
    public List<string> Parameters { get; set; } = [];
    public string WorkerUrl { get; set; } = "http://127.0.0.1:8777";
    public string WorkerToken { get; set; } = "bimtwin";
    public bool AlsoExportModel { get; set; } = true;

    /// <summary>Which category bundle the extract collects - see <see cref="ExportScope"/>.</summary>
    public string? CategoryScope { get; set; }

    /// <summary>Write the room schedule alongside. Only the architectural model has rooms.</summary>
    public bool ExportRooms { get; set; }

    /// <summary>
    /// Which document these settings belong to. Carried on the instance so
    /// <see cref="Save"/> keeps its parameterless signature and the dialog
    /// needs to know nothing about the keying.
    /// </summary>
    [JsonIgnore]
    public string? DocumentKey { get; set; }

    /// <summary>Document title, kept only so the stored file is readable by a human.</summary>
    [JsonIgnore]
    public string? DocumentTitle { get; set; }

    public static string Path => PathUnder("BimTwin");

    /// <summary>
    /// Where the product used to keep this file, before the FabTwin -> BimTwin
    /// rename. Read once, on first load, so an upgrade does not silently throw
    /// away a dozen hand-picked BIM parameters and a worker token.
    /// </summary>
    private static string LegacyPath => PathUnder("FabTwin");

    private static string PathUnder(string product) => System.IO.Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
        product,
        "export-settings.json");

    /// <summary>
    /// Settings for one document. <paramref name="documentKey"/> is
    /// `doc.ProjectInformation.UniqueId`; pass null only when it cannot be
    /// read, in which case the shared and seed values still apply but nothing
    /// is remembered per document.
    /// </summary>
    public static ExportSettings Load(string? documentKey, string? documentTitle = null)
    {
        var store = Store.Read();
        var settings = store.For(documentKey);
        settings.DocumentKey = documentKey;
        settings.DocumentTitle = documentTitle;
        return settings;
    }

    /// <summary>Returns an error string rather than throwing: losing settings must not lose an export.</summary>
    public string? Save()
    {
        try
        {
            var store = Store.Read();
            store.Put(this);
            store.Version = Store.CurrentVersion;
            Directory.CreateDirectory(System.IO.Path.GetDirectoryName(Path)!);
            Store.BackUpV1Once();
            File.WriteAllText(Path, JsonSerializer.Serialize(store, Json), new UTF8Encoding(false));
            return null;
        }
        catch (Exception error)
        {
            return error.Message;
        }
    }

    internal static readonly JsonSerializerOptions Json = new()
    {
        WriteIndented = true,
        PropertyNameCaseInsensitive = true,
        // Parameter names here are Korean and Japanese.
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping,
    };

    /// <summary>
    /// The on-disk shape. Three parts, because they have different scopes:
    /// <list type="bullet">
    /// <item><c>Shared</c> - the worker endpoint, which is a property of this
    /// machine, not of any model.</item>
    /// <item><c>Documents</c> - everything that is genuinely per-model.</item>
    /// <item><c>Seed</c> - what a document that has never been exported starts
    /// from. Deliberately excludes ViewName and BaseName: seeding those is the
    /// overwrite bug this type exists to prevent.</item>
    /// </list>
    /// </summary>
    internal sealed class Store
    {
        public const int CurrentVersion = 2;

        /// <summary>
        /// Schema version, and it must default to 0 rather than
        /// <see cref="CurrentVersion"/>.
        ///
        /// A v1 file has no `version` key and none of its property names match
        /// this type, so deserialising one yields an all-defaults Store. With a
        /// default of 2 that store passes the "already v2" test, the migration
        /// branch below becomes unreachable, and every setting silently reverts
        /// to its default - including the worker token, which then 401s against
        /// a worker started with a different one. Measured, not hypothetical.
        /// </summary>
        public int Version { get; set; }
        public SharedPart Shared { get; set; } = new();
        public DocumentPart Seed { get; set; } = new();
        public Dictionary<string, DocumentPart> Documents { get; set; } = [];

        internal sealed class SharedPart
        {
            public string WorkerUrl { get; set; } = "http://127.0.0.1:8777";
            public string WorkerToken { get; set; } = "bimtwin";
        }

        internal sealed class DocumentPart
        {
            public string? Title { get; set; }
            public string? ViewName { get; set; }
            public string? OutputFolder { get; set; }
            public string? BaseName { get; set; }
            public List<string> Parameters { get; set; } = [];
            public bool AlsoExportModel { get; set; } = true;
            public string? CategoryScope { get; set; }
            public bool ExportRooms { get; set; }
        }

        public ExportSettings For(string? documentKey)
        {
            var part = documentKey is not null && Documents.TryGetValue(documentKey, out var found)
                ? found
                : null;

            return new ExportSettings
            {
                // Null for a document never exported here, so the caller's
                // `??=` fallbacks (document title, first available 3D view)
                // decide - which is the whole point.
                ViewName = part?.ViewName,
                BaseName = part?.BaseName,
                OutputFolder = part?.OutputFolder ?? Seed.OutputFolder,
                Parameters = [.. (part?.Parameters ?? Seed.Parameters)],
                AlsoExportModel = part?.AlsoExportModel ?? Seed.AlsoExportModel,
                // Not seeded: the scope is the document's discipline, and
                // inheriting it is how the architectural model would quietly
                // get collected with the MEP category list.
                CategoryScope = part?.CategoryScope,
                ExportRooms = part?.ExportRooms ?? false,
                WorkerUrl = Shared.WorkerUrl,
                WorkerToken = Shared.WorkerToken,
            };
        }

        public void Put(ExportSettings settings)
        {
            Shared.WorkerUrl = settings.WorkerUrl;
            Shared.WorkerToken = settings.WorkerToken;

            // Parameter picks and the output folder carry across documents
            // usefully - IfcGUID, 유형, 레벨 are not model-specific - so the
            // next unexported model starts from them.
            Seed.OutputFolder = settings.OutputFolder;
            Seed.Parameters = [.. settings.Parameters];
            Seed.AlsoExportModel = settings.AlsoExportModel;

            if (settings.DocumentKey is null)
            {
                return;
            }

            Documents[settings.DocumentKey] = new DocumentPart
            {
                Title = settings.DocumentTitle,
                ViewName = settings.ViewName,
                OutputFolder = settings.OutputFolder,
                BaseName = settings.BaseName,
                Parameters = [.. settings.Parameters],
                AlsoExportModel = settings.AlsoExportModel,
                CategoryScope = settings.CategoryScope,
                ExportRooms = settings.ExportRooms,
            };
        }

        /// <summary>
        /// Keep the pre-keying file before the first v2 write.
        ///
        /// The v2 shape is unreadable to an older build - it would find the
        /// file, parse nothing it recognises, and silently start from
        /// defaults. Same reasoning as the FabTwin migration above: copy, do
        /// not destroy, so rolling back costs nothing.
        /// </summary>
        public static void BackUpV1Once()
        {
            try
            {
                if (!File.Exists(Path))
                {
                    return;
                }

                var backup = System.IO.Path.ChangeExtension(Path, ".v1.json");
                if (File.Exists(backup))
                {
                    return;
                }

                var existing = JsonSerializer.Deserialize<Store>(File.ReadAllText(Path), Json);
                if (existing is null || existing.Version < 2)
                {
                    File.Copy(Path, backup);
                }
            }
            catch
            {
                // A backup that cannot be written must not stop the save that
                // matters.
            }
        }

        public static Store Read()
        {
            foreach (var path in new[] { Path, LegacyPath })
            {
                try
                {
                    if (!File.Exists(path))
                    {
                        continue;
                    }

                    var text = File.ReadAllText(path);
                    var store = JsonSerializer.Deserialize<Store>(text, Json);
                    if (store is not null && store.Version >= CurrentVersion)
                    {
                        return store;
                    }

                    // v1 was a single flat record with no document dimension.
                    // Its worker endpoint and parameter picks are still good;
                    // its ViewName and BaseName belong to whichever model
                    // happened to be exported last, so they are dropped rather
                    // than inherited by every other model.
                    var flat = JsonSerializer.Deserialize<ExportSettings>(text, Json);
                    if (flat is not null)
                    {
                        return new Store
                        {
                            Shared = { WorkerUrl = flat.WorkerUrl, WorkerToken = flat.WorkerToken },
                            Seed =
                            {
                                OutputFolder = flat.OutputFolder,
                                Parameters = [.. flat.Parameters],
                                AlsoExportModel = flat.AlsoExportModel,
                            },
                        };
                    }
                }
                catch
                {
                    // Corrupt file, unreadable directory, schema drift from an
                    // older build - all of them mean "use defaults", none of
                    // them mean "fail". Fall through to the next candidate.
                }
            }

            return new Store();
        }
    }
}
