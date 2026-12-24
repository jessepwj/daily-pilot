// Windows UI Automation helper for Daily Pilot AI Hub. Same idea and same answers as macos_ax.swift's ui-* commands:
// hand over a window's control tree as it is, and act on one control of it. What each control is for is decided in
// Python (hub/uimap.py), so it can be corrected without touching this file.
// Compiled on the user's machine by the compiler that ships with Windows, so only C# 5 syntax here.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Automation;

static class Program
{
    [DllImport("user32.dll")] static extern bool SetProcessDPIAware();
    [DllImport("user32.dll")] static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern void SwitchToThisWindow(IntPtr h, bool altTab);
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint pid);
    [DllImport("user32.dll")] static extern int GetWindowTextLength(IntPtr h);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] static extern IntPtr GetWindow(IntPtr h, uint cmd);
    delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc p, IntPtr l);
    [DllImport("user32.dll")] static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
    [DllImport("user32.dll")] static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] static extern bool AttachThreadInput(uint a, uint b, bool on);
    [DllImport("kernel32.dll")] static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll")] static extern bool GetCursorPos(out POINT p);
    [DllImport("user32.dll")] static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] static extern uint SendInput(uint n, INPUT[] i, int size);
    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUTINFO i);
    [DllImport("user32.dll")] static extern IntPtr OpenInputDesktop(uint flags, bool inherit, uint access);
    [DllImport("user32.dll")] static extern bool CloseDesktop(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr WindowFromPoint(POINT p);
    [DllImport("user32.dll")] static extern IntPtr GetAncestor(IntPtr h, uint flags);
    [DllImport("user32.dll")] static extern bool EnumChildWindows(IntPtr h, EnumProc p, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("oleacc.dll")] static extern int AccessibleObjectFromWindow(IntPtr h, uint id, ref Guid iid, out IntPtr o);
    [DllImport("oleacc.dll")] static extern int AccessibleChildren(IntPtr parent, int start, int n, [Out] Variant[] kids, out int got);
    [DllImport("oleacc.dll")] static extern int ObjectFromLresult(IntPtr answer, ref Guid iid, IntPtr flags, out IntPtr o);
    [DllImport("UIAutomationCore.dll")] static extern bool UiaHasServerSideProvider(IntPtr h);
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, IntPtr w, IntPtr l, uint how, uint ms, out IntPtr answer);
    [DllImport("user32.dll")] static extern bool IsHungAppWindow(IntPtr h);
    [DllImport("oleaut32.dll")] static extern int VariantClear(ref Variant v);
    [DllImport("ole32.dll")] static extern int CoRegisterPSClsid(ref Guid iid, ref Guid proxy);
    [StructLayout(LayoutKind.Sequential)] struct Variant { public short vt, r1, r2, r3; public IntPtr a, b; }
    [StructLayout(LayoutKind.Sequential)] struct POINT { public int X, Y; }
    [StructLayout(LayoutKind.Sequential)] struct RECT { public int L, T, R, B; }
    [DllImport("user32.dll")] static extern bool GetWindowRect(IntPtr h, out RECT r);
    [StructLayout(LayoutKind.Sequential)] struct LASTINPUTINFO { public uint cbSize; public uint dwTime; }
    [StructLayout(LayoutKind.Sequential)] struct KEYBDINPUT { public ushort vk, scan; public uint flags, time; public IntPtr extra; }
    [StructLayout(LayoutKind.Sequential)] struct MOUSEINPUT { public int dx, dy; public uint data, flags, time; public IntPtr extra; }
    [StructLayout(LayoutKind.Explicit)] struct INPUTUNION { [FieldOffset(0)] public MOUSEINPUT mi; [FieldOffset(0)] public KEYBDINPUT ki; }
    [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint type; public INPUTUNION u; }

    static string[] argv;

    static string Arg(string name)
    {
        for (int i = 1; i + 1 < argv.Length; i++) if (argv[i] == name) return argv[i + 1];
        return "";
    }

    static bool Has(string name) { return Array.IndexOf(argv, name) > 0; }

    // What has to be put back after using a window. Every way out goes through Finish().
    static IntPtr liveWin = IntPtr.Zero;     // was minimized, shown at the very bottom meanwhile
    static IntPtr frontWas = IntPtr.Zero;    // set only when another window had to give up the front
    static bool frontUsed = false;
    static POINT mouseWas;
    static bool mouseUsed = false;
    static double idleBefore = -1;           // Windows counts our own keys as somebody at the computer: noted before the first of them
    static System.Windows.Forms.DataObject owed;  // what was on the clipboard, or null for nothing, while something of ours is there
    static volatile bool lending = false;
    static readonly List<ushort> down = new List<ushort>();  // keys being held
    static volatile bool cut = false;        // out of time: nothing more is pressed, see Overdue()
    static int answered = 0;
    static bool serving = false;             // one program for many requests, see Serve()

    static double IdleSeconds()
    {
        var li = new LASTINPUTINFO();
        li.cbSize = (uint)Marshal.SizeOf(typeof(LASTINPUTINFO));
        GetLastInputInfo(ref li);
        return unchecked((uint)Environment.TickCount - li.dwTime) / 1000.0;
    }

    // ---- The display. With it off, Chromium apps put their pages to sleep, minimized or not; and a computer nobody sits
    // at switches it off after some minutes, which is just when it is used from the phone.
    delegate uint PowerCallback(IntPtr context, uint type, IntPtr setting);
    [StructLayout(LayoutKind.Sequential)] struct PowerSubscriber { public PowerCallback call; public IntPtr context; }
    [DllImport("powrprof.dll")] static extern uint PowerSettingRegisterNotification(ref Guid setting, uint flags, ref PowerSubscriber who, out IntPtr handle);
    [DllImport("kernel32.dll")] static extern uint SetThreadExecutionState(uint flags);
    static volatile int display = -1;        // 0 off, 1 on, 2 dimmed; Windows says so at once when asked, and on every change
    static PowerSubscriber told;
    static bool keepOn = false;              // it stays on as long as this program is asked things, see Serve()

    static bool DisplayOff()
    {
        if (display < 0)
        {
            var what = new Guid("2b84c20e-ad23-4ddf-93db-05ffbd7efca5");  // of this session, the one Chromium goes by
            told.call = delegate(IntPtr c, uint type, IntPtr s) { if (type == 0x8013) display = Marshal.ReadInt32(s, 20); return 0; };
            IntPtr h;
            try { if (PowerSettingRegisterNotification(ref what, 2, ref told, out h) == 0) for (int i = 0; i < 30 && display < 0; i++) Thread.Sleep(10); }
            catch (Exception) { }
            if (display < 0) display = 1;
        }
        return display == 0;
    }

    static void WakeDisplay(bool stay = true)
    {
        keepOn |= stay;
        if (!DisplayOff()) return;
        if (idleBefore < 0) idleBefore = IdleSeconds();
        var move = new INPUT[1];
        move[0].u.mi.flags = 1;
        foreach (int dx in new[] { 1, -1 }) { move[0].u.mi.dx = dx; SendInput(1, move, Marshal.SizeOf(typeof(INPUT))); }
        for (int i = 0; i < 40 && DisplayOff(); i++) Thread.Sleep(100);
        Thread.Sleep(500);
    }

    static bool IsWebApp(IntPtr top)
    {
        var kind = new StringBuilder(64);
        GetClassName(top, kind, 64);
        return kind.ToString().StartsWith("Chrome_");
    }

    // A minimized web window stops drawing and answers with an empty tree. Show it behind everything, without focus.
    static void MakeLive(IntPtr h)
    {
        if (!IsIconic(h)) return;
        liveWin = h;
        ShowWindow(h, 4);
        SetWindowPos(h, new IntPtr(1), 0, 0, 0, 0, 0x0013);
        Thread.Sleep(450);
    }

    [DllImport("dwmapi.dll")] static extern int DwmGetWindowAttribute(IntPtr h, int what, out int value, int size);
    [DllImport("user32.dll")] static extern int GetWindowLong(IntPtr h, int what);
    [DllImport("user32.dll")] static extern bool GetLayeredWindowAttributes(IntPtr h, out uint key, out byte solid, out uint how);

    // ---- A window that others cover altogether. Chromium apps put their page away then, as if they were minimized: two such
    // apps, both maximized, are enough. It need not stay in sight, though: they only find out when some window moves.

    // Some have two pages, one inside the other: the inner one is put away, the frame stays, and its controls go on saying
    // what was there at that moment. How many pages a window has is known once its tree was read (Tree).

    static readonly Dictionary<IntPtr, int> pagesOf = new Dictionary<IntPtr, int>();
    static readonly Dictionary<IntPtr, int> inVain = new Dictionary<IntPtr, int>();     // when it was last waited for, and stayed asleep

    static bool PageAway(IntPtr h)
    {
        int all;
        return IsWebApp(h) && !IsIconic(h) && PageWindows(h) < (pagesOf.TryGetValue(h, out all) ? Math.Max(1, all) : 1);
    }

    static bool Covered(IntPtr h)
    {
        RECT r;
        GetWindowRect(h, out r);
        var own = Rectangle.Intersect(Rectangle.FromLTRB(r.L, r.T, r.R, r.B), System.Windows.Forms.SystemInformation.VirtualScreen);
        using (var left = new Region(own))
        {
            for (IntPtr w = GetWindow(h, 3); w != IntPtr.Zero; w = GetWindow(w, 3))
            {
                int hidden, look = GetWindowLong(w, -20);
                if (!IsWindowVisible(w) || IsIconic(w) || (look & 0x20) != 0) continue;
                if (DwmGetWindowAttribute(w, 14, out hidden, 4) == 0 && hidden != 0) continue;
                uint key, how;
                byte solid;
                if ((look & 0x80000) != 0 && !(GetLayeredWindowAttributes(w, out key, out solid, out how) && how == 2 && solid == 255)) continue;  // can be seen through
                GetWindowRect(w, out r);
                left.Exclude(Rectangle.FromLTRB(r.L, r.T, r.R, r.B));
            }
            // A window is some pixels larger than what one sees of it, a maximized one on all four sides: with two screens
            // that lies on the other one, under nothing.
            using (var plain = new System.Drawing.Drawing2D.Matrix())
                foreach (var part in left.GetRegionScans(plain)) if (part.Width > 20 && part.Height > 20) return false;
            return true;
        }
    }

    // On top for the blink of an eye, without focus, and back to below the window that covered it.
    static void Uncover(IntPtr h)
    {
        uint own, other;
        GetWindowThreadProcessId(h, out own);
        IntPtr above = GetWindow(h, 3);
        for (; above != IntPtr.Zero; above = GetWindow(above, 3))
        {
            GetWindowThreadProcessId(above, out other);
            if (other != own && IsWindowVisible(above)) break;  // its own little windows come along
        }
        SetWindowPos(h, new IntPtr(-1), 0, 0, 0, 0, 0x0013);  // above all others, and then no longer: the only way without focus
        SetWindowPos(h, new IntPtr(-2), 0, 0, 0, 0, 0x0013);
        for (int i = 0; i < 150 && PageAway(h); i++)
        {
            if (i % 20 == 0) SetWindowPos(h, IntPtr.Zero, 0, 0, 0, 0, 0x0033);  // "the frame has changed": that is when they look
            Thread.Sleep(10);
        }
        if (above != IntPtr.Zero) SetWindowPos(h, above, 0, 0, 0, 0, 0x0013);
        if (PageAway(h) && PageWindows(h) > 0) pagesOf[h] = PageWindows(h);  // the other one is not shown at all: not to be waited for again
    }

    // Its page is to be there. may: whether the window may be shown for a moment, should it be covered.
    static void Reveal(IntPtr h, bool may)
    {
        if (!PageAway(h)) return;
        WakeDisplay();
        if (!PageAway(h) || !Covered(h)) return;
        if (!may) Finish(Fail(Arg("--op") != "" ? "needs_foreground" : "window_covered", "窗口被别的窗口完全盖住了"), 6);
        Uncover(h);
    }

    static void PutBack()
    {
        if (mouseUsed) { SetCursorPos(mouseWas.X, mouseWas.Y); mouseUsed = false; }
        if (frontWas != IntPtr.Zero) { ToFront(frontWas); frontWas = IntPtr.Zero; }
        if (liveWin != IntPtr.Zero) { ShowWindow(liveWin, 7); liveWin = IntPtr.Zero; }
        if (pressedOn != IntPtr.Zero) pressedAt = Environment.TickCount;
    }

    // Some apps come to the front by themselves when one of their buttons is pressed from behind, at once or a moment later.
    // Nobody asked for that: whoever was in front gets it back, unless a key or the mouse was used since.
    static IntPtr pressedOn = IntPtr.Zero, inFront = IntPtr.Zero;
    static int pressedAt, handedBack;

    static void NoteFront(IntPtr h)
    {
        IntPtr now = GetForegroundWindow();
        pressedOn = now == h ? IntPtr.Zero : h;
        inFront = now;
        pressedAt = Environment.TickCount;
        handedBack = 0;
    }

    static void StayBehind()
    {
        if (pressedOn == IntPtr.Zero) return;
        double since = unchecked((uint)(Environment.TickCount - pressedAt)) / 1000.0;
        if (since > 12 || IdleSeconds() < since - 0.1 || handedBack > 3) { pressedOn = IntPtr.Zero; return; }
        if (GetForegroundWindow() != pressedOn || !IsWindowVisible(inFront)) return;
        if (idleBefore < 0) idleBefore = IdleSeconds();
        ToFront(inFront);
        handedBack++;
        pressedAt = Environment.TickCount;
    }

    static bool ToFront(IntPtr h)
    {
        uint pid, me = GetCurrentThreadId();
        for (int i = 0; i < 4; i++)
        {
            IntPtr now = GetForegroundWindow();
            if (now == h) return true;
            // Windows only lets the program with the last input change the front window: a mouse move by nothing at all.
            var none = new INPUT[1];
            SendInput(1, none, Marshal.SizeOf(typeof(INPUT)));
            uint other = GetWindowThreadProcessId(now, out pid);
            bool tied = i % 2 == 0 && AttachThreadInput(me, other, true);
            SetForegroundWindow(h);
            if (tied) AttachThreadInput(me, other, false);
            if (i == 2 && GetForegroundWindow() != h) SwitchToThisWindow(h, true);
            Thread.Sleep(80 + 60 * i);
        }
        return GetForegroundWindow() == h;
    }

    static void NeedScreen(string why)
    {
        if (!Has("--allow-foreground")) Finish(Fail("needs_foreground", why), 6);
    }

    static void BringUp(IntPtr h)
    {
        IntPtr now = GetForegroundWindow();
        if (now != h && frontWas == IntPtr.Zero) frontWas = now;
        frontUsed = true;
        if (!mouseUsed) { GetCursorPos(out mouseWas); mouseUsed = true; }
        if (!ToFront(h)) Finish(Fail("no_front", "窗口没能到前台"), 5);
        Thread.Sleep(150);
    }

    static void Finish(Dictionary<string, object> o, int code)
    {
        if (Interlocked.Exchange(ref answered, 1) != 0) Thread.Sleep(Timeout.Infinite);  // the other one is at it, see Overdue()
        PutBack();
        o["frontmostUnchanged"] = !frontUsed;
        if (idleBefore >= 0) o["idleBefore"] = idleBefore;
        var js = new JavaScriptSerializer();
        js.MaxJsonLength = int.MaxValue;
        js.RecursionLimit = 64;
        var outp = new StreamWriter(Console.OpenStandardOutput(), new UTF8Encoding(false));
        outp.Write(js.Serialize(o) + "\n");
        outp.Flush();
        MsaaNode.LetGo();
        if (!serving) Environment.Exit(code);
        Thread.CurrentThread.Abort();  // goes through every "catch" on the way out
    }

    static Dictionary<string, object> Fail(string code, string error)
    {
        return new Dictionary<string, object> { { "ok", false }, { "code", code }, { "error", error } };
    }

    static List<IntPtr> TopWindows(HashSet<uint> pids)
    {
        var hits = new List<IntPtr>();
        EnumWindows(delegate(IntPtr h, IntPtr l)
        {
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            if (pids.Contains(pid) && IsWindowVisible(h) && GetWindow(h, 4) == IntPtr.Zero && GetWindowTextLength(h) > 0) hits.Add(h);
            return true;
        }, IntPtr.Zero);
        return hits;
    }

    static string TitleOf(IntPtr h)
    {
        var sb = new StringBuilder(512);
        GetWindowText(h, sb, 512);
        return sb.ToString();
    }

    static void Apps()
    {
        var byName = new Dictionary<string, Dictionary<string, object>>();
        EnumWindows(delegate(IntPtr h, IntPtr l)
        {
            if (!IsWindowVisible(h) || GetWindow(h, 4) != IntPtr.Zero || GetWindowTextLength(h) == 0) return true;
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            try
            {
                var p = Process.GetProcessById((int)pid);
                string path = "";
                try { path = p.MainModule.FileName; } catch (Exception) { }
                string key = (path == "" ? p.ProcessName : path).ToLowerInvariant();
                if (byName.ContainsKey(key)) return true;
                string shown = p.ProcessName;
                try { var d = FileVersionInfo.GetVersionInfo(path).FileDescription; if (!string.IsNullOrEmpty(d)) shown = d; } catch (Exception) { }
                byName[key] = new Dictionary<string, object> { { "bundle", p.ProcessName }, { "name", shown }, { "path", path }, { "pid", (int)pid } };
            }
            catch (Exception) { }
            return true;
        }, IntPtr.Zero);
        Finish(new Dictionary<string, object> { { "ok", true }, { "apps", new List<object>(byName.Values) } }, 0);
    }

    static string Cap(string s, int n)
    {
        if (s == null) return "";
        return s.Length > n ? s.Substring(0, n) + "…" : s;
    }

    static T Cached<T>(AutomationElement e, AutomationProperty p, T fallback)
    {
        try { object v = e.GetCachedPropertyValue(p, true); return v is T ? (T)v : fallback; } catch (Exception) { return fallback; }
    }

    static IntPtr FindWindowOf(string bundle)
    {
        IntPtr h = MainWindowOf(bundle);
        // It has stopped taking messages, for a moment or for good. Whatever it is asked now only piles up on it.
        for (int i = 0; IsHungAppWindow(h); i++)
        {
            if (i == 60) Finish(Fail("app_hung", "软件没有响应"), 1);
            Thread.Sleep(100);
        }
        return h;
    }

    static IntPtr MainWindowOf(string bundle)
    {
        var pids = new HashSet<uint>();
        foreach (var p in Process.GetProcessesByName(bundle)) pids.Add((uint)p.Id);
        if (pids.Count == 0) Finish(Fail("app_not_running", "软件没有打开"), 2);
        var ws = TopWindows(pids);
        if (ws.Count == 0) Finish(Fail("window_not_found", "软件没有打开的窗口"), 3);
        int n;
        if (int.TryParse(Arg("--window"), out n) && n >= 0 && n < ws.Count) return ws[n];
        // Notices, floating helpers and call windows are small; the conversation is in the big one. Minimized windows have
        // no size to speak of and only count when there is nothing else.
        IntPtr best = IntPtr.Zero;
        long most = 0;
        foreach (var h in ws)
        {
            RECT r;
            if (IsIconic(h) || !GetWindowRect(h, out r)) continue;
            long area = (long)(r.R - r.L) * (r.B - r.T);
            if (area > most * 13 / 10) { best = h; most = area; }
        }
        if (most > 90000) return best;
        foreach (var h in ws) if (IsIconic(h)) return h;
        return best != IntPtr.Zero ? best : ws[0];
    }

    static CacheRequest Wanted(TreeScope scope)
    {
        var c = new CacheRequest();
        c.TreeScope = scope;
        c.TreeFilter = Automation.RawViewCondition;
        c.AutomationElementMode = AutomationElementMode.Full;
        foreach (var p in new AutomationProperty[] {
            AutomationElement.ControlTypeProperty, AutomationElement.NameProperty, AutomationElement.AutomationIdProperty,
            AutomationElement.ClassNameProperty, AutomationElement.BoundingRectangleProperty, AutomationElement.IsEnabledProperty,
            AutomationElement.HasKeyboardFocusProperty, AutomationElement.IsKeyboardFocusableProperty, AutomationElement.HelpTextProperty, AutomationElement.LocalizedControlTypeProperty,
            AutomationElement.IsTextPatternAvailableProperty,
            ValuePattern.ValueProperty, ValuePattern.IsReadOnlyProperty, SelectionItemPattern.IsSelectedProperty, ExpandCollapsePattern.ExpandCollapseStateProperty }) c.Add(p);
        return c;
    }

    static readonly HashSet<IntPtr> pages = new HashSet<IntPtr>();  // windows that have shown theirs: looking for it takes half a second

    // The first question makes a Chromium window start building its tree: wait until the page is there.
    static void AwaitPage(IntPtr h, AutomationElement root)
    {
        if (pages.Contains(h)) return;
        for (int i = 0; i < 24; i++)
        {
            if (HasPage(root)) { pages.Add(h); return; }
            Thread.Sleep(100);
        }
    }

    static bool HasPage(AutomationElement root)
    {
        try
        {
            var doc = root.FindFirst(TreeScope.Descendants, new PropertyCondition(AutomationElement.ControlTypeProperty, ControlType.Document));
            return doc == null ? !root.Current.ClassName.StartsWith("Chrome_") : TreeWalker.RawViewWalker.GetFirstChild(doc) != null;
        }
        catch (Exception) { return true; }
    }

    // ---- Older Chromium (many Electron apps) has no UI Automation of its own; .NET translates its MSAA answers one
    // by one, about 80 ms per control. Asking MSAA directly takes a fraction of a millisecond, as long as .NET stays out of
    // it: its wrappers ask the app several things about every control before handing it over, 2.5 ms each.
    //
    // And the translator must never be used, slow or not. It goes up from the page to the desktop and along the windows
    // there, and it is the app that has to ask them, on its own window thread: one program that hangs holds it up, ten
    // seconds for every window and every question. The updater of VS Code waits for hours without taking a message;
    // WorkBuddy stood still for as long as we went on reading it.

    static bool SpeaksUia(IntPtr h) { return UiaHasServerSideProvider(h); }

    // MSAA of its own, and nothing newer. For a window that has neither, Windows answers, on our side.
    static bool OnlyMsaa(IntPtr h)
    {
        IntPtr answer, o;
        var sw = Stopwatch.StartNew();
        if (SpeaksUia(h)) return false;
        if (sw.ElapsedMilliseconds > 700 || SendMessageTimeout(h, 0x003D, IntPtr.Zero, new IntPtr(-4), 2, 2000, out answer) == IntPtr.Zero)
        {
            Finish(Fail("ax_timeout", "软件没有反应"), 1);  // too busy to say: no guessing
            return false;
        }
        var acc = new Guid("618736E0-3C3D-11CF-810C-00AA00389B71");
        if (answer == IntPtr.Zero || ObjectFromLresult(answer, ref acc, IntPtr.Zero, out o) < 0) return false;
        if (o != IntPtr.Zero) Marshal.Release(o);
        return true;
    }

    // Where UI Automation may begin: at the whole window, or at the page in it when the frame around it has none. Zero:
    // nowhere, something in it only speaks MSAA and would be translated.
    static IntPtr UiaWindow(IntPtr top)
    {
        if (IsWebApp(top))
        {
            if (!OnlyMsaa(top)) return top;
            IntPtr page = PageWindow(top);
            return page != IntPtr.Zero && SpeaksUia(page) ? page : IntPtr.Zero;
        }
        var inside = new List<IntPtr>();  // of a program that is no web page itself, but shows one
        EnumChildWindows(top, delegate(IntPtr w, IntPtr l) { if (IsWindowVisible(w) && IsWebApp(w)) inside.Add(w); return true; }, IntPtr.Zero);
        return inside.Exists(OnlyMsaa) ? IntPtr.Zero : top;
    }

    static IntPtr PageWindow(IntPtr top) { int n; return PageWindow(top, out n); }

    static int PageWindows(IntPtr top) { int n; PageWindow(top, out n); return n; }

    static IntPtr PageWindow(IntPtr top, out int count)
    {
        IntPtr best = IntPtr.Zero;
        long area = 0;
        int n = 0;
        EnumChildWindows(top, delegate(IntPtr h, IntPtr l)
        {
            var sb = new StringBuilder(64);
            GetClassName(h, sb, 64);
            if (sb.ToString() != "Chrome_RenderWidgetHostHWND" || !IsWindowVisible(h)) return true;
            RECT r;
            GetWindowRect(h, out r);
            long a = (long)(r.R - r.L) * (r.B - r.T);
            if (a > 90000) n++;
            if (a > area) { area = a; best = h; }
            return true;
        }, IntPtr.Zero);
        count = best == IntPtr.Zero ? 0 : Math.Max(1, n);
        return best;
    }

    // The page's own window, when the page only speaks MSAA.
    static IntPtr MsaaPage(IntPtr top)
    {
        IntPtr best = PageWindow(top);
        // Minimized for a while, an app takes its page's window away. It brings it back some time after being shown.
        for (int i = 0; best == IntPtr.Zero && i < 40 && IsWebApp(top) && Arg("--via") != "uia"; i++)
        {
            Thread.Sleep(100);
            best = PageWindow(top);
        }
        for (int i = 0; best != IntPtr.Zero; i++)
        {
            if (SpeaksUia(best)) return IntPtr.Zero;
            if (i == 3 || Arg("--via") == "msaa") break;  // one that is only just starting may take a moment to know; the caller remembers the answer
            Thread.Sleep(100);
        }
        return best;
    }

    static readonly Dictionary<int, string> msaaRole = new Dictionary<int, string> {
        { 2, "MenuBar" }, { 11, "Menu" }, { 12, "MenuItem" }, { 15, "Document" }, { 16, "Pane" }, { 18, "Window" }, { 20, "Group" }, { 21, "Separator" },
        { 22, "ToolBar" }, { 24, "Table" }, { 26, "HeaderItem" }, { 28, "DataItem" }, { 29, "Cell" }, { 30, "Hyperlink" }, { 33, "List" }, { 34, "ListItem" },
        { 35, "Tree" }, { 36, "TreeItem" }, { 37, "TabItem" }, { 40, "Image" }, { 41, "Text" }, { 42, "Edit" }, { 43, "Button" }, { 44, "CheckBox" },
        { 45, "RadioButton" }, { 46, "ComboBox" }, { 48, "ProgressBar" }, { 56, "SplitButton" }, { 57, "SplitButton" }, { 60, "Tab" }, { 62, "SplitButton" } };

    static T Try<T>(Func<T> f, T fallback) { try { return f(); } catch (Exception) { return fallback; } }

    // One control, by the numbers of IAccessible's functions (oleacc.h). What is given out is counted, and given back by
    // LetGo on a thread of the same kind.
    class MsaaNode
    {
        delegate int CountFn(IntPtr me, out int n);
        delegate int StringFn(IntPtr me, Variant child, out IntPtr s);
        delegate int VariantFn(IntPtr me, Variant child, out Variant v);
        delegate int BoxFn(IntPtr me, out int x, out int y, out int w, out int h, Variant child);
        delegate int DoFn(IntPtr me, Variant child);
        delegate int SelectFn(IntPtr me, int how, Variant child);
        delegate int PutFn(IntPtr me, Variant child, IntPtr s);
        static class Fn<T> { public static readonly ConcurrentDictionary<IntPtr, T> All = new ConcurrentDictionary<IntPtr, T>(); }
        static ConcurrentBag<IntPtr> held = new ConcurrentBag<IntPtr>(), kept = new ConcurrentBag<IntPtr>();
        static Guid iid = new Guid("618736E0-3C3D-11CF-810C-00AA00389B71");

        // Office and the like put a slow general translator in the place of the one Windows has for this interface.
        static MsaaNode() { var own = new Guid("03022430-ABC4-11D0-BDE2-00AA001A1953"); CoRegisterPSClsid(ref iid, ref own); }

        readonly IntPtr acc;
        readonly Variant child;

        MsaaNode(IntPtr p, int id) { acc = p; child.vt = 3; child.a = (IntPtr)id; }

        T F<T>(int slot)
        {
            IntPtr f = Marshal.ReadIntPtr(Marshal.ReadIntPtr(acc), slot * IntPtr.Size);
            return Fn<T>.All.GetOrAdd(f, k => (T)(object)Marshal.GetDelegateForFunctionPointer(k, typeof(T)));
        }

        string Str(int slot)
        {
            IntPtr p;
            if (F<StringFn>(slot)(acc, child, out p) != 0 || p == IntPtr.Zero) return "";
            try { return Marshal.PtrToStringBSTR(p); } finally { Marshal.FreeBSTR(p); }
        }

        int Num(int slot, int fallback)
        {
            Variant v;
            if (F<VariantFn>(slot)(acc, child, out v) != 0) return fallback;
            if (v.vt == 3) return (int)(v.a.ToInt64() & 0xFFFFFFFF);
            VariantClear(ref v);
            return 0;
        }

        public string Name() { return Str(10); }
        public string Value() { return Str(11); }
        public string Describe() { return Str(12); }
        public int Role() { return Num(13, -1); }  // -1: it is gone
        public int State() { return Num(14, 0); }
        public string Action() { return Str(20); }
        public bool Focus() { return F<SelectFn>(21)(acc, 1, child) >= 0; }
        public bool Box(out int x, out int y, out int w, out int h) { return F<BoxFn>(22)(acc, out x, out y, out w, out h, child) == 0; }
        public bool Do() { return F<DoFn>(25)(acc, child) >= 0; }

        public bool Set(string text)
        {
            IntPtr s = Marshal.StringToBSTR(text);
            try { return F<PutFn>(27)(acc, child, s) >= 0; } finally { Marshal.FreeBSTR(s); }
        }

        public string Kind()
        {
            string kind;
            return msaaRole.TryGetValue(Role(), out kind) ? kind : "Group";
        }

        public List<MsaaNode> Kids()
        {
            var res = new List<MsaaNode>();
            int count, got;
            if (child.a != IntPtr.Zero || F<CountFn>(8)(acc, out count) != 0 || count <= 0) return res;
            var raw = new Variant[count];
            if (AccessibleChildren(acc, 0, count, raw, out got) < 0) return res;
            for (int i = 0; i < got; i++)
            {
                if (raw[i].vt == 3) { res.Add(new MsaaNode(acc, (int)(raw[i].a.ToInt64() & 0xFFFFFFFF))); continue; }
                IntPtr p;
                if (raw[i].vt == 9 && raw[i].a != IntPtr.Zero && Marshal.QueryInterface(raw[i].a, ref iid, out p) == 0) { held.Add(p); res.Add(new MsaaNode(p, 0)); }
                VariantClear(ref raw[i]);
            }
            return res;
        }

        public static MsaaNode Of(IntPtr window)
        {
            IntPtr p;
            if (AccessibleObjectFromWindow(window, 0xFFFFFFFC, ref iid, out p) < 0 || p == IntPtr.Zero) return null;
            held.Add(p);
            return new MsaaNode(p, 0);
        }

        public static void LetGo() { LetGo(held); }

        static void LetGo(ConcurrentBag<IntPtr> these)
        {
            IntPtr p;
            while (these.TryTake(out p)) Marshal.Release(p);
        }

        // What the last look has seen stays known until the next one is done: an app answers six times faster for a control
        // that is out already.
        public static void Keep()
        {
            var old = kept;
            kept = held;
            held = new ConcurrentBag<IntPtr>();
            Parallel.For(0, 8, delegate(int j) { LetGo(old); });
        }
    }

    static string MsaaText(MsaaNode n)
    {
        var b = new StringBuilder();
        foreach (var k in n.Kids()) b.Append(k.Kind() == "Text" ? k.Name() : MsaaText(k));
        return b.ToString();
    }

    static MsaaNode MsaaRootNow(IntPtr page)
    {
        var root = MsaaNode.Of(page);
        return root != null && root.Kids().Count > 0 ? root : null;
    }

    static MsaaNode MsaaRoot(IntPtr page)
    {
        // The first question makes the page build its tree.
        for (int i = 0; i < 30; i++)
        {
            var root = MsaaRootNow(page);
            if (root != null) return root;
            Thread.Sleep(100);
        }
        return null;
    }

    // One part of the page the caller has no use for right now (--leave <path>): a long conversation, when only the text
    // box and its buttons matter. Its own row is there, what is below it is not. How far along that path a control is:
    // 0 at the top, -1 off it.
    static readonly List<int> leave = new List<int>();

    static int Along(int above, int nth)
    {
        return above >= 0 && above < leave.Count && leave[above] == nth ? above + 1 : -1;
    }

    static bool LeftOut(int along) { return leave.Count > 0 && along == leave.Count; }

    static List<object> MsaaWalk(MsaaNode root, int max, Stopwatch sw, out bool truncated, out int lost)
    {
        var rows = new List<object>();
        var level = new List<object[]> { new object[] { root, -1, 0, 0, false } };  // control, parent, place, along, one of many
        int gone = 0;
        truncated = false;
        while (level.Count > 0)
        {
            if (rows.Count + level.Count > max || sw.ElapsedMilliseconds > 9000) { truncated = true; break; }
            var told = new object[level.Count][];
            var kids = new List<MsaaNode>[level.Count];
            var at = level;
            Parallel.For(0, at.Count, new ParallelOptions { MaxDegreeOfParallelism = 8 }, delegate(int j)
            {
                var it = at[j];
                if (!MsaaRow((MsaaNode)it[0], (int)it[1], (int)it[2], LeftOut((int)it[3]), (bool)it[4], out told[j], out kids[j])) Interlocked.Increment(ref gone);
            });
            int first = rows.Count;
            rows.AddRange(told);
            level = new List<object[]>();
            for (int j = 0; j < kids.Length; j++)
                for (int i = 0; i < kids[j].Count; i++) level.Add(new object[] { kids[j][i], first + j, i, Along((int)at[j][3], i), kids[j].Count > 12 });
        }
        lost = gone;
        return rows;
    }

    // Every question here is a round trip to the app, and its window stands still meanwhile: ask no more than needed.
    // False when the control is gone.
    static bool MsaaRow(MsaaNode n, int parent, int nth, bool leaf, bool oneOfMany, out object[] row, out List<MsaaNode> kids)
    {
        int role = n.Role();
        string kind, name = n.Name();
        if (!msaaRole.TryGetValue(role, out kind)) kind = "Group";
        bool text = kind == "Text", lineBreak = kind == "Group" && name != "" && name.Trim('\r', '\n') == "", plain = text || kind == "Group";
        int x = 0, y = 0, w = 0, ht = 0, state = text || lineBreak ? 0 : n.State();
        if (!lineBreak) n.Box(out x, out y, out w, out ht);
        int flags = ((state & 1) != 0 ? 1 : 0) | ((state & 2) != 0 ? 2 : 0) | ((state & 4) != 0 ? 4 : 0) | ((state & 0x200) != 0 ? 8 : 0) | ((state & 0x40) != 0 ? 32 : 0) | ((state & 0x100000) != 0 ? 64 : 0);
        string more = plain ? "" : n.Describe(), value = plain ? "" : n.Value();
        kids = leaf || lineBreak || (text && oneOfMany && name != "") ? new List<MsaaNode>() : n.Kids();
        row = new object[] { parent, nth, kind, "", Cap(name, 6000), Cap(more, 200), Cap(value, 24000), "", "", "", "", "", "", x, y, w, ht, flags };
        return role >= 0;
    }

    static void MsaaTree(IntPtr h, IntPtr page, int max, bool wasMin)
    {
        var sw = Stopwatch.StartNew();
        var rows = new List<object>();
        bool truncated = false;
        // Every question waits for the app's own window thread. Several at a time keep that thread going instead of
        // waking it up for each: one level of the tree after the other, answers in the order of the page.
        MsaaNode.LetGo();  // those of this thread
        var work = new Thread(delegate()
        {
            var root = MsaaRoot(page);
            if (root == null) return;
            // A page that is being redrawn takes controls away while they are asked: look again, keep the best of three.
            int least = int.MaxValue;
            for (int go = 0; go < 3 && least > 0 && (go == 0 || sw.ElapsedMilliseconds < 1500); go++)
            {
                bool cut;
                int lost;
                var got = MsaaWalk(root, max, sw, out cut, out lost);
                if (lost < least) { least = lost; rows = got; truncated = cut; }
            }
            MsaaNode.Keep();
            if (!serving) MsaaNode.Keep();
        });
        work.SetApartmentState(ApartmentState.MTA);
        work.Start();
        work.Join();
        if (rows.Count == 0) return;
        uint pid;
        GetWindowThreadProcessId(h, out pid);
        Finish(new Dictionary<string, object> { { "ok", true }, { "rows", rows }, { "truncated", truncated }, { "ms", (int)sw.ElapsedMilliseconds },
            { "window", TitleOf(h) }, { "minimized", wasMin }, { "pid", (int)pid }, { "os", "windows" }, { "via", "msaa" } }, 0);
    }

    // A window, and nothing on it yet.
    static void Bare(IntPtr h, bool wasMin)
    {
        RECT r;
        uint pid;
        GetWindowRect(h, out r);
        GetWindowThreadProcessId(h, out pid);
        var rows = new List<object> { new object[] { -1, 0, "Window", "", TitleOf(h), "", "", "", "", "", "", "", "", r.L, r.T, r.R - r.L, r.B - r.T, 0 } };
        Finish(new Dictionary<string, object> { { "ok", true }, { "rows", rows }, { "truncated", false }, { "ms", 0 },
            { "window", TitleOf(h) }, { "minimized", wasMin }, { "pid", (int)pid }, { "os", "windows" }, { "via", "msaa" } }, 0);
    }

    static string Kind(AutomationElement e) { return e.Current.ControlType.ProgrammaticName.Replace("ControlType.", ""); }

    // ---- One control, whichever of the two interfaces its page answers on.
    abstract class Ctl
    {
        public abstract string Text();
        public abstract bool Press();
        // A plain text field takes a value. A rich text box only believes what is typed or pasted into it.
        public abstract bool Plain();
        public abstract void Set(string text);
        public abstract void Focus();
        public abstract bool Focused();
        public abstract System.Windows.Rect Box();
    }

    class UiaCtl : Ctl
    {
        readonly AutomationElement e;
        public UiaCtl(AutomationElement el) { e = el; }
        public override string Text() { return TextOf(e); }
        public override bool Press() { return Program.Press(e); }
        public override bool Plain()
        {
            object p;
            return e.TryGetCurrentPattern(ValuePattern.Pattern, out p) && !((ValuePattern)p).Current.IsReadOnly && TreeWalker.RawViewWalker.GetFirstChild(e) == null;
        }
        public override void Set(string text) { ((ValuePattern)e.GetCurrentPattern(ValuePattern.Pattern)).SetValue(text); }
        public override void Focus() { e.SetFocus(); }
        public override bool Focused() { return e.Current.HasKeyboardFocus; }
        public override System.Windows.Rect Box() { return e.Current.BoundingRectangle; }
    }

    class MsaaCtl : Ctl
    {
        readonly MsaaNode n;
        public MsaaCtl(MsaaNode node) { n = node; }
        public override string Text()
        {
            string v = n.Value();
            return v == "" ? MsaaText(n) : v;
        }
        public override bool Press() { return n.Action() != "" && n.Do(); }
        public override bool Plain() { return (n.State() & 0x40) == 0 && n.Kids().Count == 0; }
        public override void Set(string text) { n.Set(text); }
        public override void Focus() { n.Focus(); }
        public override bool Focused() { return (n.State() & 4) != 0; }
        public override System.Windows.Rect Box()
        {
            int x, y, w, h;
            n.Box(out x, out y, out w, out h);
            return new System.Windows.Rect(x, y, Math.Max(w, 0), Math.Max(h, 0));
        }
    }

    static int[] PathArg()
    {
        var parts = Arg("--path").Split(new char[] { '.' }, StringSplitOptions.RemoveEmptyEntries);
        return Array.ConvertAll(parts, int.Parse);
    }

    static Ctl Target(AutomationElement root)
    {
        string role = Arg("--role"), name = Arg("--name");
        AutomationElement e = root;
        foreach (int n in PathArg())
        {
            AutomationElement k = null;
            try { k = TreeWalker.RawViewWalker.GetFirstChild(e); for (int i = 0; i < n && k != null; i++) k = TreeWalker.RawViewWalker.GetNextSibling(k); } catch (Exception) { }
            e = k;
            if (e == null) break;
        }
        Func<AutomationElement, bool> same = delegate(AutomationElement c)
        {
            try { return Kind(c) == role && (name != "" ? (c.Current.Name ?? "").StartsWith(name) : InPlace(new UiaCtl(c))); } catch (Exception) { return false; }
        };
        if (e != null && same(e)) return new UiaCtl(e);
        // The page was redrawn meanwhile: take the only control of the same kind and name (or place), never guess between two.
        AutomationElement hit = null;
        foreach (AutomationElement c in root.FindAll(TreeScope.Descendants, Condition.TrueCondition))
        {
            if (!same(c)) continue;
            if (hit != null) { hit = null; break; }
            hit = c;
        }
        if (hit == null) Finish(Fail("stale", "界面刚变过，要重新识别"), 5);
        return new UiaCtl(hit);
    }

    // A control without a name is told by where it was: pages are redrawn while an answer is written, and the button that
    // now has its number may be quite another one. A text box may have grown or shrunk.
    static bool InPlace(Ctl c)
    {
        var p = Arg("--box").Split(',');
        if (p.Length != 4 || Arg("--role") == "Edit") return true;
        var r = c.Box();
        double[] want = Array.ConvertAll(p, double.Parse);
        return Math.Abs(r.X - want[0]) <= 24 && Math.Abs(r.Y - want[1]) <= 24 && Math.Abs(r.Width - want[2]) <= 6 && Math.Abs(r.Height - want[3]) <= 6;
    }

    static Ctl MsaaTarget(IntPtr page)
    {
        string role = Arg("--role"), name = Arg("--name");
        var root = MsaaRoot(page);
        if (root == null) Finish(Fail("empty_tree", "软件没有交出界面内容"), 4);
        Func<MsaaNode, bool> same = delegate(MsaaNode n)
        {
            return n.Kind() == role && (name != "" ? n.Name().StartsWith(name) : InPlace(new MsaaCtl(n)));
        };
        var at = root;
        foreach (int i in PathArg())
        {
            var kids = at.Kids();
            at = i < kids.Count ? kids[i] : null;
            if (at == null) break;
        }
        if (at != null && same(at)) return new MsaaCtl(at);
        MsaaNode hit = null;
        var queue = new Queue<MsaaNode>();
        queue.Enqueue(root);
        for (int seen = 0; queue.Count > 0 && seen < 9000; seen++)
        {
            var n = queue.Dequeue();
            if (same(n))
            {
                if (hit != null) { hit = null; break; }
                hit = n;
            }
            foreach (var k in n.Kids()) queue.Enqueue(k);
        }
        if (hit == null) Finish(Fail("stale", "界面刚变过，要重新识别"), 5);
        return new MsaaCtl(hit);
    }

    static string TextOf(AutomationElement e)
    {
        object p;
        try { if (e.TryGetCurrentPattern(ValuePattern.Pattern, out p)) { var v = ((ValuePattern)p).Current.Value; if (!string.IsNullOrEmpty(v)) return v; } } catch (Exception) { }
        try { if (e.TryGetCurrentPattern(TextPattern.Pattern, out p)) return ((TextPattern)p).DocumentRange.GetText(-1); } catch (Exception) { }
        return "";
    }

    static string Squash(string s)
    {
        var b = new StringBuilder();
        foreach (char c in s ?? "") if (!char.IsWhiteSpace(c) && c != '\ufeff' && c != '\ufffc' && c != '\u200b') b.Append(c);
        return b.ToString();
    }

    static bool Press(AutomationElement e)
    {
        object p;
        try { if (e.TryGetCurrentPattern(InvokePattern.Pattern, out p)) { ((InvokePattern)p).Invoke(); return true; } } catch (Exception) { }
        try { if (e.TryGetCurrentPattern(SelectionItemPattern.Pattern, out p)) { ((SelectionItemPattern)p).Select(); return true; } } catch (Exception) { }
        try { if (e.TryGetCurrentPattern(TogglePattern.Pattern, out p)) { ((TogglePattern)p).Toggle(); return true; } } catch (Exception) { }
        try { if (e.TryGetCurrentPattern(ExpandCollapsePattern.Pattern, out p)) { ((ExpandCollapsePattern)p).Expand(); return true; } } catch (Exception) { }
        return false;
    }

    static void Key(ushort vk, bool press, uint extra)
    {
        if (press && cut) Thread.Sleep(Timeout.Infinite);
        var i = new INPUT[1];
        i[0].type = 1;
        i[0].u.ki.vk = vk;
        i[0].u.ki.flags = (press ? 0u : 2u) | extra;
        lock (down) if (press) down.Add(vk); else down.Remove(vk);
        SendInput(1, i, Marshal.SizeOf(typeof(INPUT)));
        Thread.Sleep(12);
    }

    static void Mouse(uint flags)
    {
        if (flags == 2 && cut) Thread.Sleep(Timeout.Infinite);
        var i = new INPUT[1];
        i[0].type = 0;
        i[0].u.mi.flags = flags;
        SendInput(1, i, Marshal.SizeOf(typeof(INPUT)));
        Thread.Sleep(30);
    }

    static void Chord(string key)
    {
        var parts = key.ToLowerInvariant().Split('+');
        var mods = new List<ushort>();
        ushort vk = 0;
        uint extra = 0;
        foreach (var k in parts)
        {
            if (k == "cmd" || k == "ctrl") mods.Add(0x11);
            else if (k == "shift") mods.Add(0x10);
            else if (k == "return") vk = 0x0D;
            else if (k == "escape") vk = 0x1B;
            else if (k == "delete") vk = 0x08;
            else if (k == "v") vk = 0x56;
            else if (k == "a") vk = 0x41;
            else if (k == "end") { vk = 0x23; extra = 1; }
        }
        if (vk == 0) Finish(Fail("bad_key", "不认识的按键"), 1);
        foreach (var m in mods) Key(m, true, 0);
        Key(vk, true, extra);
        Key(vk, false, extra);
        foreach (var m in mods) Key(m, false, 0);
    }

    // What is on the clipboard for one paste. The app reads it when it gets round to it, which can take seconds the first
    // time; given back too early, the paste would bring in whatever the owner had copied.
    class Lent : System.Windows.Forms.DataObject
    {
        public bool Read;
        public override object GetData(string format, bool autoConvert)
        {
            if (format == "UnicodeText" || format == "Text" || format == "FileDrop") Read = true;
            return base.GetData(format, autoConvert);
        }
    }

    [DllImport("ole32.dll")] static extern int OleIsCurrentClipboard(System.Runtime.InteropServices.ComTypes.IDataObject o);

    static void Pump(int ms)
    {
        for (var sw = Stopwatch.StartNew(); sw.ElapsedMilliseconds < ms; Thread.Sleep(15)) System.Windows.Forms.Application.DoEvents();
    }

    // The clipboard is borrowed and given back; clipboard histories are told to ignore what we put there. Returns whether
    // anybody came to fetch it (that may also have been a program that watches the clipboard).
    static bool Paste(Ctl into, string text, string[] files)
    {
        var keep = new System.Windows.Forms.DataObject();
        bool had = false;
        System.Windows.Forms.IDataObject old = null;
        try { old = System.Windows.Forms.Clipboard.GetDataObject(); }  // asks for a second when another program has it open
        catch (Exception) { Finish(Fail("clipboard_busy", "剪贴板正被别的程序占着，过一会儿再发"), 5); }
        // The usual formats first: asking an office program for all of its own can take minutes.
        for (int all = 0; all < 2 && !had && old != null; all++)
            foreach (var f in all == 0 ? new string[] { "UnicodeText", "Text", "HTML Format", "Rich Text Format", "FileDrop", "Bitmap", "PNG" } : old.GetFormats(false))
                try { if (old.GetDataPresent(f, false)) { var v = old.GetData(f, false); if (v != null) { keep.SetData(f, v); had = true; } } }
                catch (Exception) { }
        var d = new Lent();
        if (files != null) d.SetData("FileDrop", files);
        else d.SetText(text, System.Windows.Forms.TextDataFormat.UnicodeText);
        d.SetData("ExcludeClipboardContentFromMonitorProcessing", new MemoryStream(new byte[4]));
        if (cut) Thread.Sleep(Timeout.Infinite);
        owed = had ? keep : null;
        lending = true;
        try
        {
            System.Windows.Forms.Clipboard.SetDataObject(d, false, 8, 60);
            Pump(120);
            string want = Squash(text), was = Squash(into.Text()), last = "";
            d.Read = false;  // whoever looked so far only watches the clipboard
            Chord("ctrl+v");
            for (var sw = Stopwatch.StartNew(); sw.ElapsedMilliseconds < 6000; )
            {
                Pump(90);
                if (files != null) { if (d.Read) break; continue; }
                string now = Squash(into.Text());
                if (now.Contains(want) || (d.Read && now != was && now == last)) break;  // rich boxes may turn "- " into a bullet
                last = now;
            }
            Pump(files != null ? 700 : 60);
            if (OleIsCurrentClipboard(d) != 0) lending = false;  // somebody copied something meanwhile: that is theirs
        }
        finally { ReturnClipboard(); }
        return d.Read;
    }

    static void ReturnClipboard()
    {
        if (!lending) return;
        try { if (owed != null) System.Windows.Forms.Clipboard.SetDataObject(owed, true, 8, 60); else System.Windows.Forms.Clipboard.Clear(); } catch (Exception) { }
        lending = false;
    }

    [DllImport("user32.dll")] static extern IntPtr GetClipboardOwner();

    // The other side stops waiting in a moment and would end this program with everything still borrowed: put it back, say
    // so, and go. The thread that is stuck in some call into the app does nothing more.
    static void Overdue(Thread t)
    {
        cut = true;
        t.Abort();
        t.Join(500);
        if (Thread.VolatileRead(ref answered) != 0)  // it was done at that very moment
        {
            if (!t.Join(800)) Environment.Exit(1);
            cut = false;
            return;
        }
        ushort[] held;
        lock (down) held = down.ToArray();
        foreach (var vk in held) Key(vk, false, 0);
        uint owner;
        GetWindowThreadProcessId(GetClipboardOwner(), out owner);
        if (owner == (uint)Process.GetCurrentProcess().Id) ReturnClipboard();
        serving = false;
        Finish(Fail("ax_timeout", "软件没有反应"), 1);
    }

    static void ClickOn(IntPtr h, Ctl c)
    {
        var r = c.Box();
        if (r.IsEmpty || r.Width < 2 || r.Height < 2) Finish(Fail("not_visible", "按钮不在屏幕上"), 5);
        POINT p;
        p.X = (int)(r.X + r.Width / 2);
        p.Y = (int)(r.Y + r.Height / 2);
        // The point must really belong to that window: something else may cover it.
        if (GetAncestor(WindowFromPoint(p), 2) != h) Finish(Fail("covered", "按钮被别的窗口挡住"), 5);
        SetCursorPos(p.X, p.Y);
        Thread.Sleep(160);
        Mouse(2);
        Mouse(4);
        Thread.Sleep(200);
    }

    // Keys go to whatever has the focus, and "select all, delete" in a list instead of the text box would be a disaster.
    static void TakeFocus(IntPtr h, Ctl c)
    {
        for (int i = 0; i < 14; i++)
        {
            try { if (i % 5 == 0) c.Focus(); } catch (Exception) { }
            if (i == 9) ClickOn(h, c);
            Thread.Sleep(60);
            if (Try(() => c.Focused(), false)) return;
        }
        Finish(Fail("no_focus", "输入框没拿到焦点"), 5);
    }

    static void Act()
    {
        string op = Arg("--op");
        idleBefore = IdleSeconds();
        IntPtr h = FindWindowOf(Arg("--bundle"));
        StayBehind();
        NoteFront(h);
        WakeDisplay();
        MakeLive(h);
        Reveal(h, Has("--allow-foreground"));
        IntPtr page = MsaaPage(h), from = page != IntPtr.Zero ? page : UiaWindow(h);
        if (from == IntPtr.Zero) Finish(Fail("empty_tree", "软件没有交出界面内容"), 4);
        Ctl c;
        if (page != IntPtr.Zero) c = MsaaTarget(page);
        else
        {
            var root = AutomationElement.FromHandle(from);
            AwaitPage(h, root);
            c = Target(root);
        }
        var ok = new Dictionary<string, object> { { "ok", true } };
        if (op == "value") { ok["value"] = c.Text(); Finish(ok, 0); }
        if (op == "press")
        {
            if (c.Press()) { Thread.Sleep(120); ok["how"] = "press"; Finish(ok, 0); }
            op = "click";
        }
        if (op == "click")
        {
            NeedScreen("这个按钮只认鼠标");
            BringUp(h);
            ClickOn(h, c);
            ok["how"] = "click";
            Finish(ok, 0);
        }
        if (op == "fill")
        {
            string text = File.ReadAllText(Arg("--text-file"), Encoding.UTF8).Trim(), how = "", got = c.Text();
            if (c.Plain())
            {
                try { c.Set(text); how = "value"; Thread.Sleep(220); got = c.Text(); } catch (Exception) { }
            }
            if (Squash(got) != Squash(text) || (how == "" && text != ""))
            {
                NeedScreen("后台填不进输入框");
                BringUp(h);
                TakeFocus(h, c);
                if (Squash(c.Text()) != "") { Chord("ctrl+a"); Chord("delete"); Thread.Sleep(80); }
                if (text != "") Paste(c, text, null);
                how = "paste";
                got = c.Text();
            }
            bool same = Squash(got) == Squash(text);
            Finish(new Dictionary<string, object> { { "ok", same }, { "code", same ? "" : "fill_failed" }, { "error", same ? "" : "文字没有填进输入框" }, { "how", how }, { "value", got } }, same ? 0 : 5);
        }
        if (op == "images")
        {
            var files = new List<string>();
            for (int i = 1; i + 1 < argv.Length; i++) if (argv[i] == "--image-file" && File.Exists(argv[i + 1])) files.Add(Path.GetFullPath(argv[i + 1]));
            if (files.Count == 0) Finish(Fail("no_image", "没有图片"), 1);
            NeedScreen("图片只能粘贴进最前面的窗口");
            BringUp(h);
            TakeFocus(h, c);
            Chord("ctrl+end");  // behind the words, not among them
            if (!Paste(c, null, files.ToArray())) Finish(Fail("image_failed", "图片没能贴进输入框"), 5);
            ok["how"] = "paste";
            Finish(ok, 0);
        }
        if (op == "key")
        {
            NeedScreen("按键只能发给最前面的窗口");
            BringUp(h);
            TakeFocus(h, c);
            Chord(Arg("--key"));
            Thread.Sleep(120);
            ok["how"] = "key";
            Finish(ok, 0);
        }
        Finish(Fail("bad_op", op), 1);
    }

    // Keep a minimized window alive (at the very bottom, without focus) while the phone is looking at it.
    static void Live()
    {
        IntPtr h = FindWindowOf(Arg("--bundle"));
        bool was = IsIconic(h);
        if (Arg("--op") == "off") { if (!was) ShowWindow(h, 7); }
        else
        {
            WakeDisplay();
            if (was) MakeLive(h);
            if (Has("--uncover") && PageAway(h) && Covered(h)) Uncover(h);
            liveWin = IntPtr.Zero;
        }
        Finish(new Dictionary<string, object> { { "ok", true }, { "wasMinimized", was } }, 0);
    }

    static bool Locked()
    {
        IntPtr d = OpenInputDesktop(0, false, 0x0001);
        if (d != IntPtr.Zero) CloseDesktop(d);
        return d == IntPtr.Zero;
    }

    // The primary screen as whoever sits there sees it, as a small JPEG.
    static void Shot()
    {
        if (Locked()) Finish(Fail("screen_locked", "电脑锁着屏，看不到桌面"), 1);
        WakeDisplay(false);
        var b = System.Windows.Forms.Screen.PrimaryScreen.Bounds;
        int w;
        if (!int.TryParse(Arg("--width"), out w) || w > b.Width) w = b.Width;
        using (var full = new Bitmap(b.Width, b.Height, PixelFormat.Format24bppRgb))
        {
            using (var g = Graphics.FromImage(full)) g.CopyFromScreen(b.Location, System.Drawing.Point.Empty, b.Size);
            SaveSmall(full, (double)w / b.Width);
        }
        Finish(new Dictionary<string, object> { { "ok", true }, { "width", w } }, 0);
    }

    static void SaveSmall(Image full, double scale)
    {
        int q;
        if (!int.TryParse(Arg("--quality"), out q)) q = 72;
        using (var small = new Bitmap(Math.Max(1, (int)Math.Round(full.Width * scale)), Math.Max(1, (int)Math.Round(full.Height * scale)), PixelFormat.Format24bppRgb))
        {
            using (var g = Graphics.FromImage(small))
            {
                g.Clear(System.Drawing.Color.White);  // behind what is see-through
                g.InterpolationMode = System.Drawing.Drawing2D.InterpolationMode.HighQualityBicubic;
                g.DrawImage(full, 0, 0, small.Width, small.Height);
            }
            var how = new EncoderParameters(1);
            how.Param[0] = new EncoderParameter(System.Drawing.Imaging.Encoder.Quality, (long)q);
            foreach (var c in ImageCodecInfo.GetImageEncoders()) if (c.FormatID == ImageFormat.Jpeg.Guid) small.Save(Arg("--out"), c, how);
        }
    }

    // A picture file as a small JPEG. --edge: its longer side at most; with --short: its shorter side, the longer one at most that.
    static void Picture()
    {
        using (var full = Image.FromFile(Arg("--in")))
        {
            try
            {
                int turned = full.GetPropertyItem(0x0112).Value[0];  // how the camera was held
                if (turned == 3) full.RotateFlip(RotateFlipType.Rotate180FlipNone);
                else if (turned == 6) full.RotateFlip(RotateFlipType.Rotate90FlipNone);
                else if (turned == 8) full.RotateFlip(RotateFlipType.Rotate270FlipNone);
            }
            catch (ArgumentException) { }  // nothing said about it
            double a = Math.Max(full.Width, full.Height), b = Math.Min(full.Width, full.Height), edge = double.Parse(Arg("--edge")), most;
            double scale = double.TryParse(Arg("--short"), out most) ? Math.Min(edge / b, most / a) : edge / a;
            SaveSmall(full, Math.Min(1.0, scale));
        }
        Finish(new Dictionary<string, object> { { "ok", true } }, 0);
    }

    // The phone shows this screen, live. It asks again every minute; when it no longer does, this program ends, and the
    // display may go off.
    static void Wake()
    {
        WakeDisplay();
        Finish(new Dictionary<string, object> { { "ok", !DisplayOff() } }, 0);
    }

    static void Presence()
    {
        bool locked = Locked();
        uint pid;
        GetWindowThreadProcessId(GetForegroundWindow(), out pid);
        string front = "";
        try { if (pid != 0) front = Process.GetProcessById((int)pid).ProcessName; } catch { }
        Finish(new Dictionary<string, object> { { "ok", true }, { "idleSeconds", IdleSeconds() }, { "locked", locked },
            { "frontmost", new Dictionary<string, object> { { "bundleId", front }, { "pid", (int)pid } } } }, 0);
    }

    static List<object> UiaWalk(AutomationElement root, int max, Stopwatch sw, out bool truncated)
    {
        var req = Wanted(TreeScope.Element | TreeScope.Children);
        var rows = new List<object>();
        var queue = new Queue<object[]>();
        AutomationElement first = root.GetUpdatedCache(req);
        queue.Enqueue(new object[] { first, -1, 0, 0 });
        truncated = false;
        while (queue.Count > 0)
        {
            if (rows.Count >= max || sw.ElapsedMilliseconds > 9000) { truncated = true; break; }
            var it = queue.Dequeue();
            var e = (AutomationElement)it[0];
            var ct = Cached<ControlType>(e, AutomationElement.ControlTypeProperty, ControlType.Custom);
            var r = Cached<System.Windows.Rect>(e, AutomationElement.BoundingRectangleProperty, System.Windows.Rect.Empty);
            if (r.IsEmpty) r = new System.Windows.Rect(0, 0, 0, 0);
            int flags = 0;
            if (!Cached<bool>(e, AutomationElement.IsEnabledProperty, true)) flags |= 1;
            if (Cached<bool>(e, SelectionItemPattern.IsSelectedProperty, false)) flags |= 2;
            if (Cached<bool>(e, AutomationElement.HasKeyboardFocusProperty, false)) flags |= 4;
            if (Cached<ExpandCollapseState>(e, ExpandCollapsePattern.ExpandCollapseStateProperty, ExpandCollapseState.LeafNode) == ExpandCollapseState.Expanded) flags |= 8;
            if (Cached<bool>(e, AutomationElement.IsKeyboardFocusableProperty, false)) flags |= 64;
            string kind = ct.ProgrammaticName.Replace("ControlType.", "");
            // A text box that does not say so: only something one can write in takes the focus and hands out text ranges.
            if (kind == "Group" && (flags & 64) != 0 && Cached<bool>(e, AutomationElement.IsTextPatternAvailableProperty, false)) flags |= 128;
            rows.Add(new object[] {
                it[1], it[2], kind, Cached<string>(e, AutomationElement.LocalizedControlTypeProperty, ""), Cap(Cached<string>(e, AutomationElement.NameProperty, ""), 6000), "",
                Cap(Cached<string>(e, ValuePattern.ValueProperty, ""), 24000), Cap(Cached<string>(e, AutomationElement.HelpTextProperty, ""), 200),
                Cached<string>(e, AutomationElement.AutomationIdProperty, ""), "", Cached<string>(e, AutomationElement.ClassNameProperty, ""), "", "",
                (int)r.X, (int)r.Y, (int)r.Width, (int)r.Height, flags });
            int me = rows.Count - 1;
            AutomationElementCollection kids = null;
            if (!LeftOut((int)it[3])) try { kids = e.CachedChildren; } catch (Exception) { }
            if (kids == null) continue;
            for (int i = 0; i < kids.Count; i++)
            {
                // Each child arrives without its own children: ask for them when its turn comes.
                AutomationElement k = kids[i];
                try { k = k.GetUpdatedCache(req); } catch (Exception) { }
                queue.Enqueue(new object[] { k, me, i, Along((int)it[3], i) });
            }
        }
        return rows;
    }

    // The pages among these controls, and how many of them have been put away: theirs is a window that cannot be used.
    static int PagesIn(List<object> rows, out int asleep)
    {
        int all = 0;
        asleep = 0;
        foreach (object[] r in rows)
        {
            if ((string)r[4] != "Chrome Legacy Window" || (long)(int)r[15] * (int)r[16] <= 90000) continue;
            all++;
            if (((int)r[17] & 1) != 0) asleep++;
        }
        return all;
    }

    static void Tree()
    {
        var sw = Stopwatch.StartNew();
        IntPtr h = FindWindowOf(Arg("--bundle"));
        StayBehind();
        int max;
        if (!int.TryParse(Arg("--max"), out max)) max = 9000;
        foreach (var part in (Arg("--leave") ?? "").Split('.')) { int k; if (int.TryParse(part, out k)) leave.Add(k); }
        bool wasMin = IsIconic(h);
        if (!Has("--as-is"))
        {
            if (IsWebApp(h) && PageWindow(h) == IntPtr.Zero) WakeDisplay();
            MakeLive(h);
            Reveal(h, Has("--uncover"));
        }
        IntPtr page = MsaaPage(h);
        if (page != IntPtr.Zero) MsaaTree(h, page, max, wasMin);
        IntPtr from = page != IntPtr.Zero ? IntPtr.Zero : UiaWindow(h);
        if (from == IntPtr.Zero) Bare(h, wasMin);
        AutomationElement root = AutomationElement.FromHandle(from);
        bool truncated;
        AwaitPage(h, root);
        sw.Restart();
        var rows = UiaWalk(root, max, sw, out truncated);
        if (leave.Count == 0 && rows.Count < 40 && pages.Remove(h))  // it was there earlier: perhaps the app is building it anew
        {
            AwaitPage(h, root);
            rows = UiaWalk(root, max, sw, out truncated);
        }
        int asleep, known, all = PagesIn(rows, out asleep);
        if (asleep == 0 && all > 0) pagesOf[h] = all;
        else if (asleep > 0 && !Has("--as-is") && !(pagesOf.TryGetValue(h, out known) && known < all)
            && !(inVain.TryGetValue(h, out known) && unchecked((uint)(Environment.TickCount - known)) < 30000))
        {
            pagesOf[h] = all;
            Reveal(h, Has("--uncover"));
            for (int i = 0; i < 6 && asleep > 0 && !PageAway(h); i++)  // it is back, and catches up
            {
                Thread.Sleep(200);
                sw.Restart();
                rows = UiaWalk(root, max, sw, out truncated);
                PagesIn(rows, out asleep);
            }
            if (asleep > 0) inVain[h] = Environment.TickCount;
            else inVain.Remove(h);
        }
        uint pid;
        GetWindowThreadProcessId(h, out pid);
        Finish(new Dictionary<string, object> { { "ok", true }, { "rows", rows }, { "truncated", truncated }, { "ms", (int)sw.ElapsedMilliseconds },
            { "window", TitleOf(h) }, { "minimized", wasMin }, { "pid", (int)pid }, { "os", "windows" }, { "via", "uia" } }, 0);
    }

    static void Run()
    {
        string cmd = argv.Length > 0 ? argv[0] : "";
        try
        {
            if (cmd == "ui-apps") Apps();
            else if (cmd == "ui-tree") Tree();
            else if (cmd == "ui-act") Act();
            else if (cmd == "ui-live") Live();
            else if (cmd == "ui-shot") Shot();
            else if (cmd == "ui-wake") Wake();
            else if (cmd == "picture") Picture();
            else if (cmd == "presence") Presence();
            Finish(Fail("bad_command", cmd), 1);
        }
        catch (ThreadAbortException) { }  // answered
        catch (Exception e)
        {
            Finish(Fail("exception", e.GetType().Name + ": " + e.Message), 1);
        }
    }

    // "serve": a line with the arguments as JSON in, a line with the answer out, until the other side hangs up. Starting anew
    // takes a third of a second every time, and nothing that was seen before is known any more.
    static void Serve()
    {
        serving = true;
        var stay = new Thread(delegate() { Thread.Sleep(Timeout.Infinite); });  // what Keep() holds lives as long as such a thread
        stay.SetApartmentState(ApartmentState.MTA);
        stay.IsBackground = true;
        stay.Start();
        var asked = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false));
        var js = new JavaScriptSerializer();
        for (string line; (line = asked.ReadLine()) != null; )
        {
            argv = js.Deserialize<string[]>(line);
            leave.Clear();
            frontUsed = false;
            idleBefore = -1;
            answered = 0;
            double within;
            if (!double.TryParse(Arg("--within"), System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out within)) within = 0;
            var t = new Thread(Run);
            t.SetApartmentState(ApartmentState.STA);
            t.Start();
            if (within <= 0) t.Join();
            else if (!t.Join((int)(within * 1000))) Overdue(t);
            if (keepOn) SetThreadExecutionState(0x80000003);  // for as long as this thread lives
            GC.Collect();  // wrappers hold on to the app's controls until they are collected
        }
        var bye = new Thread(delegate() { MsaaNode.Keep(); });
        bye.SetApartmentState(ApartmentState.MTA);
        bye.IsBackground = true;
        bye.Start();
        bye.Join(1500);
    }

    [STAThread]
    static void Main(string[] args)
    {
        argv = args;
        SetProcessDPIAware();
        if (args.Length > 0 && args[0] == "serve") Serve(); else Run();
    }
}
