using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Text;
using Microsoft.Win32.SafeHandles;

// A file selected in the viewer must never become a search location for the DLL.
[assembly: DefaultDllImportSearchPaths(DllImportSearchPath.AssemblyDirectory | DllImportSearchPath.System32)]

namespace IntelligentArchive
{
    [DataContract]
    internal sealed class ArchiveOverview
    {
        [DataMember(Name = "entry_count", IsRequired = true)] public ulong EntryCount { get; private set; }
        [DataMember(Name = "profile", IsRequired = true)] public string Profile { get; private set; }
        [DataMember(Name = "archive_size", IsRequired = true)] public ulong ArchiveSize { get; private set; }
        [DataMember(Name = "logical_size", IsRequired = true)] public ulong LogicalSize { get; private set; }
    }

    [DataContract]
    internal sealed class ArchiveEntry
    {
        [DataMember(Name = "id", IsRequired = true)] public ulong Id { get; private set; }
        [DataMember(Name = "path", IsRequired = true)] public string Path { get; private set; }
        [DataMember(Name = "size", IsRequired = true)] public ulong Size { get; private set; }
        [DataMember(Name = "isDirectory", IsRequired = true)] public bool IsDirectory { get; private set; }
    }

    [DataContract]
    internal sealed class ArchivePage
    {
        [DataMember(Name = "entries", IsRequired = true)] public ArchiveEntry[] Entries { get; private set; }
        [DataMember(Name = "nextCursor", IsRequired = true)] public ulong? NextCursor { get; private set; }
    }

    [DataContract]
    internal sealed class ArchivePreview
    {
        [DataMember(Name = "path", IsRequired = true)] public string Path { get; private set; }
        [DataMember(Name = "kind", IsRequired = true)] public string Kind { get; private set; }
        [DataMember(Name = "status", IsRequired = true)] public string Status { get; private set; }
        [DataMember(Name = "mimeType", IsRequired = true)] public string MimeType { get; private set; }
        [DataMember(Name = "data", IsRequired = true)] public byte[] Data { get; private set; }
        [DataMember(Name = "width")] public int? Width { get; private set; }
        [DataMember(Name = "height")] public int? Height { get; private set; }
    }

    internal sealed class ArchiveDocument : IDisposable
    {
        private readonly Native.ArchiveHandle handle;
        public ArchiveOverview Overview { get; private set; }

        private ArchiveDocument(Native.ArchiveHandle handle, ArchiveOverview overview)
        {
            this.handle = handle;
            Overview = overview;
        }

        public static ArchiveDocument Open(string path)
        {
            string full = LocalArchivePath(path);
            using (var job = Native.NewJob())
            {
                Native.ArchiveHandle reader = null;
                try
                {
                    var result = Native.WithText(full, 16384, p => Native.ia_open(p, job, out reader));
                    var overview = Native.Decode<ArchiveOverview>(result);
                    if (overview == null || reader == null || reader.IsInvalid)
                        throw new InvalidDataException("アーカイブを開けませんでした。");
                    var document = new ArchiveDocument(reader, overview);
                    reader = null;
                    return document;
                }
                finally { if (reader != null) reader.Dispose(); }
            }
        }

        private static string LocalArchivePath(string value)
        {
            if (String.IsNullOrWhiteSpace(value) || value.StartsWith(@"\\", StringComparison.Ordinal)
                || value.StartsWith("//", StringComparison.Ordinal))
                throw new IOException("ローカルドライブ上のファイルを選んでください。");
            string full = Path.GetFullPath(value);
            string root = Path.GetPathRoot(full);
            if (root == null || root.Length != 3 || root[1] != ':' || full.IndexOf(':', 2) >= 0)
                throw new IOException("ローカルドライブ上のファイルを選んでください。");
            var type = new DriveInfo(root).DriveType;
            if (type != DriveType.Fixed && type != DriveType.Removable && type != DriveType.CDRom && type != DriveType.Ram)
                throw new IOException("ローカルドライブ上のファイルを選んでください。");
            // Check each component before looking up its children: local junctions may lead to a share.
            string current = root;
            foreach (var part in full.Substring(root.Length).Split(Path.DirectorySeparatorChar))
            {
                current = Path.Combine(current, part);
                if ((File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
                    throw new IOException("再解析ポイントを経由するアーカイブは開けません。");
            }
            return full;
        }

        public ArchivePage Page(string filter, ulong cursor, int limit)
        {
            if (limit < 1 || limit > 200) throw new ArgumentOutOfRangeException("limit");
            using (var job = Native.NewJob())
                return Native.Decode<ArchivePage>(Native.WithText(filter, 512,
                    text => Native.ia_page(handle, job, text, cursor, new UIntPtr((uint)limit))));
        }

        public ArchivePreview Preview(ulong id)
        {
            using (var job = Native.NewJob())
                return Native.Decode<ArchivePreview>(Native.ia_preview(handle, job, id));
        }

        public void Dispose() { handle.Dispose(); }
    }

    internal static class Native
    {
        private const string Library = "aiarc_ffi.dll";
        private static readonly UTF8Encoding Utf8 = new UTF8Encoding(false, true);

        [StructLayout(LayoutKind.Sequential)]
        internal struct Text { public IntPtr Ptr; public UIntPtr Length; }

        [StructLayout(LayoutKind.Sequential)]
        internal struct Result { public IntPtr Ptr; public UIntPtr Length; public int Code; }

        internal sealed class JobHandle : SafeHandleZeroOrMinusOneIsInvalid
        {
            public JobHandle() : base(true) { }
            protected override bool ReleaseHandle() { ia_job_free(handle); return true; }
        }

        internal sealed class ArchiveHandle : SafeHandleZeroOrMinusOneIsInvalid
        {
            public ArchiveHandle() : base(true) { }
            protected override bool ReleaseHandle() { ia_archive_free(handle); return true; }
        }

        [DllImport(Library, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
        private static extern JobHandle ia_job_new();
        [DllImport(Library, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
        private static extern void ia_job_free(IntPtr job);
        [DllImport(Library, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
        private static extern void ia_archive_free(IntPtr archive);
        [DllImport(Library, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
        private static extern void ia_result_free(Result result);
        [DllImport(Library, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
        internal static extern Result ia_open(Text path, JobHandle job, out ArchiveHandle archive);
        [DllImport(Library, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
        internal static extern Result ia_page(ArchiveHandle archive, JobHandle job, Text query, ulong after, UIntPtr limit);
        [DllImport(Library, CallingConvention = CallingConvention.Cdecl, ExactSpelling = true)]
        internal static extern Result ia_preview(ArchiveHandle archive, JobHandle job, ulong id);

        internal static JobHandle NewJob()
        {
            var job = ia_job_new();
            if (job.IsInvalid)
            {
                job.Dispose();
                throw new InvalidOperationException("読み取り処理を開始できませんでした。");
            }
            return job;
        }

        internal static Result WithText(string text, int limit, Func<Text, Result> call)
        {
            if (text == null || text.IndexOf('\0') >= 0 || Utf8.GetByteCount(text) > limit)
                throw new ArgumentException("パスまたは検索文字列が指定可能な範囲を超えています。");
            byte[] bytes = Utf8.GetBytes(text);
            var pin = GCHandle.Alloc(bytes, GCHandleType.Pinned);
            try { return call(new Text { Ptr = pin.AddrOfPinnedObject(), Length = new UIntPtr((uint)bytes.Length) }); }
            finally { pin.Free(); }
        }

        internal static T Decode<T>(Result result)
        {
            byte[] bytes;
            try
            {
                // A page has <=200 paths of <=4096 bytes; a preview has <=128 KiB as JSON octets.
                if (result.Length.ToUInt64() > 2 * 1024 * 1024) throw new InvalidDataException("Readerの応答が大きすぎます。");
                bytes = new byte[(int)result.Length.ToUInt64()];
                if (bytes.Length > 0) Marshal.Copy(result.Ptr, bytes, 0, bytes.Length);
            }
            finally { ia_result_free(result); }

            if (result.Code != 0) throw new IOException(Utf8.GetString(bytes));
            var settings = new DataContractJsonSerializerSettings { MaxItemsInObjectGraph = 132 * 1024 };
            var serializer = new DataContractJsonSerializer(typeof(T), settings);
            using (var input = new MemoryStream(bytes, false))
                return (T)serializer.ReadObject(input);
        }
    }
}
