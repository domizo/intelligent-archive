// External desktop integration test for the installed WinForms controls.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Automation;
using System.Web.Script.Serialization;

class ViewerChecks
{
    [StructLayout(LayoutKind.Sequential)]
    struct Rect { public int Left, Top, Right, Bottom; }
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr window, out Rect rect);
    [DllImport("user32.dll")] static extern bool PrintWindow(IntPtr window, IntPtr dc, uint flags);
    [DllImport("user32.dll")] static extern bool PostMessage(IntPtr window, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr window, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    static extern IntPtr SendMessage(IntPtr window, uint msg, IntPtr w, StringBuilder text);

    static Process app;
    static AutomationElement window;
    static readonly List<string> passed = new List<string>();
    static readonly Dictionary<string, string> seen = new Dictionary<string, string>();
    static readonly string results = Path.GetFullPath("results");
    static IntPtr Handle(AutomationElement e) { return (IntPtr)e.Current.NativeWindowHandle; }

    static void Wait(string what, Func<bool> condition)
    {
        Stopwatch timer = Stopwatch.StartNew();
        while (timer.Elapsed.TotalSeconds < 18)
        {
            if (app.HasExited) throw new Exception(what + ": viewer exited " + app.ExitCode);
            try { if (condition()) return; } catch (ElementNotAvailableException) {}
            Thread.Sleep(120);
        }
        throw new Exception("Timeout: " + what);
    }

    static AutomationElement By(AutomationElement parent, AutomationProperty prop, string value)
    {
        return parent.FindFirst(TreeScope.Descendants, new PropertyCondition(prop, value));
    }

    static AutomationElement Control(string id, string label)
    {
        return By(window, AutomationElement.AutomationIdProperty, id)
            ?? (label == null ? null : By(window, AutomationElement.NameProperty, label));
    }

    static string Value(AutomationElement e)
    {
        if (e == null) return "";
        IntPtr hwnd = Handle(e);
        if (hwnd != IntPtr.Zero)
        {
            StringBuilder text = new StringBuilder(8192);
            SendMessage(hwnd, 0x000d, (IntPtr)text.Capacity, text);
            if (text.Length > 0) return text.ToString();
        }
        object pattern;
        if (e.TryGetCurrentPattern(ValuePattern.Pattern, out pattern)) return ((ValuePattern)pattern).Current.Value;
        return e.Current.Name;
    }

    static string Shows(string id, string label, string fragment)
    {
        string found = "";
        Wait(id + " contains " + fragment, delegate {
            found = Value(Control(id, label));
            if (found.Contains(fragment)) return true;
            foreach (AutomationElement candidate in window.FindAll(TreeScope.Descendants, new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Text)))
                if (candidate.Current.Name.Contains(fragment)) { found = candidate.Current.Name; return true; }
            return false;
        });
        return found;
    }

    static void Press(AutomationElement e)
    {
        if (e == null || !e.Current.IsEnabled) throw new Exception("Missing or disabled button");
        // BM_CLICK is asynchronous so a modal file dialog cannot block the test thread.
        if (Handle(e) != IntPtr.Zero) PostMessage(Handle(e), 0x00F5, IntPtr.Zero, IntPtr.Zero);
        else ((InvokePattern)e.GetCurrentPattern(InvokePattern.Pattern)).Invoke();
    }

    static void Start(string sample)
    {
        app = Process.Start(new ProcessStartInfo(Path.GetFullPath("IntelligentArchive.exe"),
            "\"" + Path.GetFullPath(sample) + "\"") { UseShellExecute = false });
        window = null;
        Wait("viewer window", delegate {
            app.Refresh();
            IntPtr hwnd = app.MainWindowHandle;
            if (hwnd == IntPtr.Zero) return false;
            window = AutomationElement.FromHandle(hwnd);
            return window != null;
        });
    }

    static void Stop()
    {
        if (app == null) return;
        if (!app.HasExited)
        {
            app.CloseMainWindow();
            if (!app.WaitForExit(2500)) { app.Kill(); app.WaitForExit(3000); }
        }
        app.Dispose(); app = null; window = null;
    }

    static void OpenDialog(string sample)
    {
        Press(Control("OpenArchive", "アーカイブを開く"));
        AutomationElement dialog = null, edit = null;
        Wait("file dialog", delegate {
            Condition match = new AndCondition(new PropertyCondition(AutomationElement.ProcessIdProperty, app.Id),
                                               new PropertyCondition(AutomationElement.ClassNameProperty, "#32770"));
            dialog = window.FindFirst(TreeScope.Descendants, match) ?? AutomationElement.RootElement.FindFirst(TreeScope.Children, match);
            if (dialog == null) return false;
            AutomationElement field = By(dialog, AutomationElement.AutomationIdProperty, "1148");
            if (field == null) return false;
            edit = field.Current.ControlType == ControlType.Edit ? field : field.FindFirst(TreeScope.Descendants,
                new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Edit));
            return edit != null && Handle(edit) != IntPtr.Zero;
        });
        // The default Open button can activate a selected directory instead of the
        // filename if focus is still in the items view. Submit from the filename edit.
        edit.SetFocus();
        string path = Path.GetFullPath(sample);
        ((ValuePattern)edit.GetCurrentPattern(ValuePattern.Pattern)).SetValue(path);
        if (Value(edit) != path) throw new Exception("Filename edit did not accept the sample path");
        IntPtr fieldWindow = Handle(edit);
        PostMessage(fieldWindow, 0x0100, (IntPtr)13, (IntPtr)0x001C0001);
        PostMessage(fieldWindow, 0x0101, (IntPtr)13, (IntPtr)unchecked((int)0xC01C0001));
        Wait("file dialog selected sample", delegate { return window.Current.Name.Contains(sample); });
    }

    static int Rows()
    {
        var list = Control("Entries", "ファイル一覧");
        return list == null ? -1 : SendMessage(Handle(list), 0x1004, IntPtr.Zero, IntPtr.Zero).ToInt32();
    }

    static AutomationElement Row(string name)
    {
        return By(Control("Entries", "ファイル一覧"), AutomationElement.NameProperty, name);
    }

    static void Capture(string name, bool landscape)
    {
        if (window.Current.ProcessId != app.Id) throw new Exception("Unexpected screenshot source");
        Rect rect;
        if (!GetWindowRect(Handle(window), out rect)) throw new Exception("Window bounds unavailable");
        int width = rect.Right - rect.Left, height = rect.Bottom - rect.Top;
        if (width < 400 || width > 4096 || height < 200 || height > 4096) throw new Exception("Unexpected window size");
        using (Bitmap image = new Bitmap(width, height))
        {
            using (Graphics g = Graphics.FromImage(image))
            {
                IntPtr dc = g.GetHdc();
                try { if (!PrintWindow(Handle(window), dc, 2)) throw new Exception("PrintWindow failed"); }
                finally { g.ReleaseHdc(dc); }
            }
            var colors = new HashSet<int>();
            int sun = 0, hills = 0;
            for (int y = 0; y < height; y += 3)
                for (int x = 0; x < width; x += 3)
                {
                    Color c = image.GetPixel(x, y);
                    colors.Add(c.ToArgb());
                    if (Math.Abs(c.R - 255) < 15 && Math.Abs(c.G - 216) < 15 && Math.Abs(c.B - 140) < 15) sun++;
                    if (Math.Abs(c.R - 47) < 15 && Math.Abs(c.G - 110) < 15 && Math.Abs(c.B - 100) < 15) hills++;
                }
            if (colors.Count < 12 || (landscape && (sun < 3 || hills < 10)))
                throw new Exception("Window rendering incomplete: colors=" + colors.Count + " sun=" + sun + " hills=" + hills);
            image.Save(Path.Combine(results, name), ImageFormat.Png);
            seen[name] = width + "x" + height;
        }
    }

    static void Pass(string name) { passed.Add(name); Console.WriteLine("PASS " + name); }

    static void Run()
    {
        Start("03-Text.aiarc");
        string text = Shows("PreviewText", "抜粋本文", "スケッチノート");
        if (!text.Contains("テキスト抜粋と部分展開の動作確認用に作成した文章です。") || Rows() != 1)
            throw new Exception("Unexpected text fixture");
        seen["excerpt"] = text.Trim();
        Capture("text.png", false);
        Pass("startup path and Japanese text preview");

        OpenDialog("01-Preview.aiarc");
        Pass("Open dialog switches archive");
        Shows("PreviewInfo", null, "サムネイル");
        Wait("first page and landscape", delegate { return Rows() == 100 && Row("00-Landscape.png") != null; });
        Capture("image.png", true);
        Pass("embedded landscape rendered");
        AutomationElement note = Row("note-000.txt");
        if (note == null) throw new Exception("Missing alternate selection");
        ((SelectionItemPattern)note.GetCurrentPattern(SelectionItemPattern.Pattern)).Select();
        Shows("PreviewText", "抜粋本文", "Notebook 0");
        Pass("row selection switches image to text");
        Press(Control("NextPage", "次のページ"));
        Wait("second page", delegate { return Rows() == 28 && Row("note-126.txt") != null; });
        Press(Control("PreviousPage", "前のページ"));
        Wait("previous page", delegate { return Rows() == 100 && Row("00-Landscape.png") != null; });
        Pass("100 and 28 rows, forward and back");
        var filter = Control("PathFilter", "パスで絞り込む");
        ((ValuePattern)filter.GetCurrentPattern(ValuePattern.Pattern)).SetValue("note-112");
        Press(Control("ApplyFilter", "絞り込む"));
        Wait("filtered row", delegate { return Rows() == 1 && Row("note-112.txt") != null; });
        Pass("path filter resets pagination");
        OpenDialog("basic-0.1.aiarc");
        Wait("basic entries", delegate { return Rows() == 2 && Row("docs/a.txt") != null; });
        Shows("PreviewInfo", null, "プレビューはありません");
        Pass("Basic listing and missing preview");
        OpenDialog("06-Damaged.aiarc");
        Wait("damaged preview entries", delegate { return Rows() == 2 && Row("docs/a.txt") != null; });
        Shows("PreviewInfo", null, "プレビューを表示できません");
        Pass("damaged preview refused while listing remains available");
        OpenDialog("04-Empty.aiarc");
        Wait("empty archive", delegate { return Rows() == 0; });
        Shows("ArchiveOverview", null, "0 件");
        Pass("empty archive");
        Stop();
        Start("invalid.aiarc");
        seen["error"] = Shows("Status", null, "開けませんでした");
        if (Rows() > 0) throw new Exception("Invalid archive populated rows");
        Pass("invalid archive rejected");
    }

    [STAThread]
    static int Main()
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        try
        {
            Run();
            var report = new { passed = passed, seen = seen };
            File.WriteAllText("observed.json", new JavaScriptSerializer().Serialize(report), new UTF8Encoding(false));
            return 0;
        }
        catch (Exception error) { Console.Error.WriteLine(error); return 1; }
        finally { Stop(); }
    }
}
