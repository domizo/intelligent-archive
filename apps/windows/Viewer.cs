using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Text;
using System.Threading.Tasks;
using System.Windows.Forms;

namespace IntelligentArchive
{
    internal static class Viewer
    {
        [STAThread]
        public static void Main(string[] args)
        {
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            Application.Run(new ArchiveWindow(args));
        }
    }

    internal sealed class ArchiveWindow : Form
    {
        const int PageSize = 100;
        const string Ready = "構造検証済み";
        readonly Button open = MakeButton("OpenArchive", "開く…", "アーカイブを開く");
        readonly Button apply = MakeButton("ApplyFilter", "絞り込む", "絞り込む");
        readonly Button previous = MakeButton("PreviousPage", "前のページ", "前のページ");
        readonly Button next = MakeButton("NextPage", "次のページ", "次のページ");
        readonly Label overview = MakeLabel("ArchiveOverview");
        readonly Label pageInfo = MakeLabel("PageInfo");
        readonly Label previewInfo = MakeLabel("PreviewInfo");
        readonly Label status = MakeLabel("Status");
        readonly TextBox filter = new TextBox { Name = "PathFilter", AccessibleName = "パスで絞り込む", MaxLength = 512, Dock = DockStyle.Fill };
        readonly ListView entries = new ListView {
            Name = "Entries", AccessibleName = "ファイル一覧", View = View.Details, FullRowSelect = true,
            HideSelection = false, MultiSelect = false, HeaderStyle = ColumnHeaderStyle.Nonclickable, Dock = DockStyle.Fill
        };
        readonly TextBox excerpt = new TextBox {
            Name = "PreviewText", AccessibleName = "抜粋本文", Multiline = true, ReadOnly = true,
            ScrollBars = ScrollBars.Vertical, BackColor = SystemColors.Window, Dock = DockStyle.Fill
        };
        readonly PictureBox thumbnail = new PictureBox {
            Name = "PreviewImage", AccessibleName = "サムネイル", AccessibleRole = AccessibleRole.Graphic,
            BackColor = SystemColors.Window, SizeMode = PictureBoxSizeMode.CenterImage, Dock = DockStyle.Fill
        };
        readonly Stack<ulong> history = new Stack<ulong>();
        ArchiveDocument document;
        ulong cursor;
        ulong? nextCursor;
        string activeFilter = "";
        bool busy, closing;

        public ArchiveWindow(string[] args)
        {
            Text = "Intelligent Archive";
            Name = "ArchiveWindow";
            Font = SystemFonts.MessageBoxFont;
            AutoScaleMode = AutoScaleMode.Font;
            ClientSize = new Size(920, 530);
            MinimumSize = new Size(670, 390);
            StartPosition = FormStartPosition.CenterScreen;

            var layout = Column(3);
            layout.Padding = new Padding(10);
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            layout.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            layout.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            var header = new TableLayoutPanel { ColumnCount = 2, RowCount = 1, Dock = DockStyle.Fill, AutoSize = true };
            header.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            header.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            header.Controls.Add(open, 0, 0);
            header.Controls.Add(overview, 1, 0);
            overview.Text = "アーカイブを開いて内容を表示します。";
            layout.Controls.Add(header, 0, 0);

            var split = new SplitContainer { Dock = DockStyle.Fill, Size = new Size(890, 420), SplitterDistance = 500 };
            split.Panel1MinSize = 250;
            split.Panel2MinSize = 160;
            layout.Controls.Add(split, 0, 1);

            var files = Column(3);
            files.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            files.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            files.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            var search = new TableLayoutPanel { ColumnCount = 3, RowCount = 1, Dock = DockStyle.Fill, AutoSize = true };
            search.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            search.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            search.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            var searchLabel = MakeLabel("FilterLabel");
            searchLabel.Text = "パス";
            search.Controls.Add(searchLabel, 0, 0);
            search.Controls.Add(filter, 1, 0);
            search.Controls.Add(apply, 2, 0);
            files.Controls.Add(search, 0, 0);
            entries.Columns.Add("パス", 350);
            entries.Columns.Add("サイズ", 100, HorizontalAlignment.Right);
            entries.Resize += delegate { entries.Columns[0].Width = Math.Max(95, entries.ClientSize.Width - entries.Columns[1].Width - SystemInformation.VerticalScrollBarWidth - 4); };
            files.Controls.Add(entries, 0, 1);
            var pages = new FlowLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, WrapContents = true };
            pages.Controls.AddRange(new Control[] { previous, next, pageInfo });
            files.Controls.Add(pages, 0, 2);
            split.Panel1.Controls.Add(files);

            var preview = Column(2);
            preview.Padding = new Padding(6, 0, 0, 0);
            preview.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            preview.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            preview.Controls.Add(previewInfo, 0, 0);
            var content = new Panel { Dock = DockStyle.Fill, BackColor = SystemColors.Window };
            content.Controls.AddRange(new Control[] { excerpt, thumbnail });
            preview.Controls.Add(content, 0, 1);
            split.Panel2.Controls.Add(preview);
            layout.Controls.Add(status, 0, 2);
            Controls.Add(layout);

            open.Click += delegate { ChooseFile(); };
            apply.Click += async delegate { await FilterPage(); };
            filter.KeyDown += async delegate(object sender, KeyEventArgs e) {
                if (e.KeyCode == Keys.Enter) { e.SuppressKeyPress = true; await FilterPage(); }
            };
            previous.Click += async delegate { if (history.Count > 0) await ChangePage(activeFilter, history.Peek(), -1); };
            next.Click += async delegate { if (nextCursor.HasValue) await ChangePage(activeFilter, nextCursor.Value, 1); };
            // Selection replacement raises a removal followed by an addition.
            entries.SelectedIndexChanged += async delegate { if (!busy) await ShowSelection(); };
            Shown += async delegate {
                if (args.Length == 1) await OpenArchive(args[0]);
                else if (args.Length > 1) status.Text = "アーカイブを1件ずつ指定してください。";
            };
            ClearPreview("プレビュー");
            EnableControls();
        }

        static TableLayoutPanel Column(int rows)
        {
            var panel = new TableLayoutPanel { ColumnCount = 1, RowCount = rows, Dock = DockStyle.Fill, Margin = Padding.Empty };
            panel.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100));
            return panel;
        }

        static Button MakeButton(string name, string caption, string accessible)
        {
            return new Button { Name = name, Text = caption, AccessibleName = accessible, AutoSize = true, UseVisualStyleBackColor = true };
        }

        static Label MakeLabel(string name)
        {
            return new Label { Name = name, AutoSize = true, Anchor = AnchorStyles.Left, UseMnemonic = false, Margin = new Padding(5, 7, 5, 7) };
        }

        // Keep the original pathname for native lookups and escape ambiguous characters only for display.
        static string DisplayName(string value)
        {
            var text = new StringBuilder();
            for (int i = 0; i < value.Length; i++) {
                int scalar = Char.ConvertToUtf32(value, i);
                var category = CharUnicodeInfo.GetUnicodeCategory(value, i);
                if (scalar == 92) text.Append(@"\\");
                else if (category == UnicodeCategory.Control || category == UnicodeCategory.Format ||
                         category == UnicodeCategory.LineSeparator || category == UnicodeCategory.ParagraphSeparator ||
                         category == UnicodeCategory.PrivateUse || (category == UnicodeCategory.SpaceSeparator && scalar != 32))
                    text.AppendFormat(@"\u{{{0:x}}}", scalar);
                else text.Append(Char.ConvertFromUtf32(scalar));
                if (scalar > 0xffff) i++;
            }
            return text.ToString();
        }

        protected override bool ProcessCmdKey(ref Message msg, Keys keyData)
        {
            if (keyData == (Keys.Control | Keys.O)) { if (!busy) ChooseFile(); return true; }
            if (keyData == (Keys.Control | Keys.F) && filter.Enabled) { filter.Focus(); filter.SelectAll(); return true; }
            return base.ProcessCmdKey(ref msg, keyData);
        }

        async void ChooseFile()
        {
            using (var picker = new OpenFileDialog {
                Title = "アーカイブを開く", Filter = "Intelligent Archive (*.aiarc)|*.aiarc|すべてのファイル (*.*)|*.*",
                RestoreDirectory = true, CheckFileExists = true, Multiselect = false
            }) {
                if (picker.ShowDialog(this) == DialogResult.OK) await OpenArchive(picker.FileName);
            }
        }

        // Only one operation owns the document at a time. Delay close until the worker releases it.
        protected override void OnFormClosing(FormClosingEventArgs e)
        {
            if (busy) { closing = true; e.Cancel = true; Hide(); }
            base.OnFormClosing(e);
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            if (document != null) document.Dispose();
            ClearPreview("");
            base.OnFormClosed(e);
        }

        void EnableControls()
        {
            bool canRead = !busy && document != null;
            open.Enabled = !busy;
            filter.Enabled = apply.Enabled = entries.Enabled = canRead;
            previous.Enabled = canRead && history.Count > 0;
            next.Enabled = canRead && nextCursor.HasValue;
        }

        void StartWork(string message)
        {
            busy = true;
            status.Text = message;
            EnableControls();
        }

        void FinishWork()
        {
            busy = false;
            if (closing) { Close(); return; }
            EnableControls();
        }

        async Task OpenArchive(string path)
        {
            if (busy) return;
            StartWork("アーカイブを確認中…");
            if (document != null) { document.Dispose(); document = null; }
            history.Clear();
            cursor = 0;
            nextCursor = null;
            activeFilter = filter.Text = "";
            entries.Items.Clear();
            pageInfo.Text = overview.Text = "";
            Text = "Intelligent Archive";
            ClearPreview("プレビュー");
            try {
                document = await Task.Run(() => ArchiveDocument.Open(path));
                var page = await Task.Run(() => document.Page("", 0, PageSize));
                var info = document.Overview;
                Text = DisplayName(Path.GetFileName(path)) + " — Intelligent Archive";
                overview.Text = String.Format("{0}　·　{1:N0} 件　·　原本 {2:N0} B　·　アーカイブ {3:N0} B",
                    info.Profile, info.EntryCount, info.LogicalSize, info.ArchiveSize);
                DisplayPage(page);
            } catch (Exception ex) {
                if (document != null) { document.Dispose(); document = null; }
                status.Text = "開けませんでした。 " + ex.Message;
            } finally { FinishWork(); }
            if (!closing && document != null) await ShowSelection();
        }

        async Task FilterPage()
        {
            if (Encoding.UTF8.GetByteCount(filter.Text) > 512) {
                status.Text = "絞り込みはUTF-8で512バイト以内にしてください。";
                return;
            }
            await ChangePage(filter.Text, 0, 0);
        }

        async Task ChangePage(string query, ulong target, int direction)
        {
            if (busy || document == null) return;
            bool loaded = false;
            StartWork("一覧を読み込み中…");
            try {
                var page = await Task.Run(() => document.Page(query, target, PageSize));
                if (direction < 0) history.Pop();
                else if (direction > 0) history.Push(cursor);
                else history.Clear();
                cursor = target;
                activeFilter = query;
                DisplayPage(page);
                loaded = true;
            } catch (Exception ex) { status.Text = "一覧を表示できません。 " + ex.Message; }
            finally { FinishWork(); }
            if (!closing && loaded) await ShowSelection();
        }

        void DisplayPage(ArchivePage page)
        {
            nextCursor = page.NextCursor;
            entries.BeginUpdate();
            try {
                entries.Items.Clear();
                ListViewItem firstFile = null;
                foreach (var entry in page.Entries) {
                    var row = new ListViewItem(DisplayName(entry.Path) + (entry.IsDirectory ? "/" : "")) { Tag = entry };
                    row.SubItems.Add(entry.IsDirectory ? "—" : entry.Size.ToString("N0") + " B");
                    entries.Items.Add(row);
                    if (!entry.IsDirectory && firstFile == null) firstFile = row;
                }
                if (entries.Items.Count > 0) (firstFile ?? entries.Items[0]).Selected = true;
            } finally { entries.EndUpdate(); }
            pageInfo.Text = String.Format("ページ {0} · {1} 件", history.Count + 1, page.Entries.Length);
            status.Text = page.Entries.Length > 0 ? Ready :
                (document.Overview.EntryCount == 0 ? "空のアーカイブです。" :
                 nextCursor.HasValue ? "このページには一致する項目がありません。次のページで検索を続けられます。" : "一致する項目はありません。");
        }

        void ClearPreview(string title)
        {
            thumbnail.Visible = excerpt.Visible = false;
            var old = thumbnail.Image;
            thumbnail.Image = null;
            if (old != null) old.Dispose();
            excerpt.Clear();
            previewInfo.Text = title;
        }

        async Task ShowSelection()
        {
            ClearPreview("プレビュー");
            if (busy || document == null || entries.SelectedItems.Count == 0) return;
            var entry = (ArchiveEntry)entries.SelectedItems[0].Tag;
            if (entry.IsDirectory) { previewInfo.Text = "フォルダー"; return; }
            StartWork("プレビューを読み込み中…");
            try {
                var data = await Task.Run(() => document.Preview(entry.Id));
                if (data == null || data.Status == "unsupported") previewInfo.Text = "プレビューはありません。";
                else if (data.Status != "ready") previewInfo.Text = "プレビューを利用できません。";
                else if (data.MimeType == "text/plain" && data.Data.Length <= 4096) {
                    excerpt.Text = new UTF8Encoding(false, true).GetString(data.Data).Replace("\r\n", "\n").Replace('\r', '\n').Replace("\n", Environment.NewLine);
                    previewInfo.Text = "テキストの抜粋";
                    excerpt.Visible = true;
                } else if (data.MimeType == "image/png" && data.Data.Length <= 128 * 1024 &&
                           data.Width >= 1 && data.Width <= 128 && data.Height >= 1 && data.Height <= 128) {
                    // The Core checks the actual IHDR dimensions, chunk whitelist and payload digest before this call.
                    using (var stream = new MemoryStream(data.Data, false))
                    using (var image = Image.FromStream(stream, false, true)) {
                        if (image.RawFormat.Guid != ImageFormat.Png.Guid || image.Width != data.Width || image.Height != data.Height)
                            throw new InvalidDataException("画像の形式またはサイズが一致しません。");
                        thumbnail.Image = new Bitmap(image);
                    }
                    previewInfo.Text = String.Format("サムネイル　{0} × {1} px", data.Width, data.Height);
                    thumbnail.Visible = true;
                } else previewInfo.Text = "プレビューはありません。";
                status.Text = Ready;
            } catch (Exception ex) { ClearPreview("プレビューを表示できません。"); status.Text = ex.Message; }
            finally { FinishWork(); }
        }
    }
}
