using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading.Tasks;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal sealed class YoudaoWindow : Form
{
    private const string Host = "fanyi.youdao.com";
    private const string TranslationPath = "#/TextTranslate";
    private const string TranslationUrl = "https://fanyi.youdao.com/" + TranslationPath;

    private readonly string profileDirectory;
    private readonly Process parent;
    private readonly IntPtr parentWindow;
    private readonly Label status;
    private readonly WebView2 view;
    private readonly Timer parentWatcher;
    private string sourceText;
    private string formScript;
    private ulong currentNavigation;
    private bool sending;
    private bool closing;

    private bool Embedded { get { return parentWindow != IntPtr.Zero; } }

    private YoudaoWindow(string profileDirectory, Process parent, IntPtr parentWindow, string text)
    {
        this.profileDirectory = profileDirectory;
        this.parent = parent;
        this.parentWindow = parentWindow;
        sourceText = text;
        Text = "有道网页翻译 · 英语拾词";
        if (Embedded) {
            TopLevel = false;
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            AutoScaleMode = AutoScaleMode.None;
            Location = Point.Empty;
            FitParentWindow();
        } else {
            StartPosition = FormStartPosition.CenterScreen;
            AutoScaleMode = AutoScaleMode.Dpi;
            ClientSize = new Size(900, 610);
            MinimumSize = new Size(640, 430);
        }

        status = new Label {
            Dock = Embedded ? DockStyle.Fill : DockStyle.Top,
            Height = 34,
            Padding = new Padding(12, 0, 8, 0),
            TextAlign = ContentAlignment.MiddleLeft,
            BackColor = Color.White,
            Text = "正在连接有道网页翻译…"
        };
        view = new WebView2 { Dock = DockStyle.Fill, DefaultBackgroundColor = Color.White };
        Controls.Add(view);
        Controls.Add(status);
        status.BringToFront();

        parentWatcher = new Timer { Interval = Embedded ? 125 : 750 };
        parentWatcher.Tick += WatchParent;
        Shown += InitializeView;
        FormClosed += delegate {
            closing = true;
            parentWatcher.Dispose();
        };
    }

    protected override CreateParams CreateParams
    {
        get {
            CreateParams window = base.CreateParams;
            if (Embedded) {
                window.Parent = parentWindow;
                window.Style = (window.Style & ~NativeHost.PopupStyle) | NativeHost.ChildStyles;
            }
            return window;
        }
    }

    [STAThread]
    private static int Main(string[] args)
    {
        int parentId;
        long handle = 0;
        if ((args.Length != 2 && args.Length != 3) || !int.TryParse(args[1], out parentId) || parentId < 1 ||
            (args.Length == 3 && (!long.TryParse(args[2], out handle) || handle < 0)))
            return 1;
        var parentWindow = new IntPtr(handle);
        if (parentWindow != IntPtr.Zero) {
            // Accept only a child HWND belonging to the process that actually started the helper.
            if (!NativeHost.IsParentProcess(parentId) || !NativeHost.IsChildWindow(parentWindow, parentId))
                return 2;
            NativeHost.MatchDpi(parentWindow);
        }

        Process parent;
        try {
            parent = Process.GetProcessById(parentId);
        } catch (ArgumentException) {
            return 1;
        }

        try {
            using (parent)
            using (var input = new StreamReader(Console.OpenStandardInput(), new UTF8Encoding(false, true))) {
                string text = input.ReadToEnd();
                if (parent.HasExited || String.IsNullOrWhiteSpace(text))
                    return 1;

                Application.EnableVisualStyles();
                Application.SetCompatibleTextRenderingDefault(false);
                using (var window = new YoudaoWindow(Path.GetFullPath(args[0]), parent, parentWindow, text)) {
                    if (parentWindow != IntPtr.Zero && !NativeHost.CheckAttachment(window.Handle, parentWindow))
                        return 2;
                    Application.Run(window);
                }
                return 0;
            }
        } catch (Exception) {
            if (parentWindow == IntPtr.Zero)
                MessageBox.Show("无法启动有道网页翻译窗口。", "英语拾词", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
    }

    private void WatchParent(object sender, EventArgs args)
    {
        if (parent.HasExited || (Embedded &&
            (!NativeHost.IsChildWindow(parentWindow, parent.Id) || !NativeHost.CheckAttachment(Handle, parentWindow)))) {
            Close();
            return;
        }
        if (Embedded)
            FitParentWindow();
    }

    private void FitParentWindow()
    {
        Size bounds;
        if (NativeHost.TryGetSize(parentWindow, out bounds) && Size != bounds)
            SetBounds(0, 0, bounds.Width, bounds.Height);
    }

    private async void InitializeView(object sender, EventArgs args)
    {
        parentWatcher.Start();
        try {
            string file = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "youdao_form.js");
            formScript = File.ReadAllText(file, Encoding.UTF8);
            var environment = await CoreWebView2Environment.CreateAsync(null, profileDirectory);
            if (closing)
                return;
            await view.EnsureCoreWebView2Async(environment);
            if (closing)
                return;

            CoreWebView2 browser = view.CoreWebView2;
            // Fit both translation columns in the small window.
            view.ZoomFactor = 0.65;
            browser.Settings.AreDevToolsEnabled = false;
            browser.Settings.AreHostObjectsAllowed = false;
            browser.Settings.IsWebMessageEnabled = false;
            browser.Settings.IsGeneralAutofillEnabled = false;
            browser.Settings.IsPasswordAutosaveEnabled = false;
            browser.NewWindowRequested += delegate(object owner, CoreWebView2NewWindowRequestedEventArgs request) {
                request.Handled = true;
                Uri uri;
                if (request.IsUserInitiated && Uri.TryCreate(request.Uri, UriKind.Absolute, out uri) && IsYoudao(uri))
                    browser.Navigate(request.Uri);
            };
            browser.PermissionRequested += delegate(object owner, CoreWebView2PermissionRequestedEventArgs request) {
                request.State = CoreWebView2PermissionState.Deny;
            };
            browser.DownloadStarting += delegate(object owner, CoreWebView2DownloadStartingEventArgs download) {
                download.Cancel = true;
            };
            browser.NavigationStarting += NavigationStarting;
            browser.NavigationCompleted += NavigationCompleted;
            if (Embedded) {
                string cssFile = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "youdao_result.css");
                string css = SerializeForPage(File.ReadAllText(cssFile, Encoding.UTF8));
                await browser.AddScriptToExecuteOnDocumentCreatedAsync(BuildEmbeddedStyleScript(css));
                if (closing)
                    return;
            }
            browser.Navigate(TranslationUrl);
        } catch (WebView2RuntimeNotFoundException) {
            if (!closing)
                status.Text = "请安装 Microsoft Edge WebView2 Runtime 后重试。";
        } catch (Exception) {
            if (!closing)
                status.Text = "无法加载有道网页翻译窗口。";
        }
    }

    private static bool IsYoudao(Uri uri)
    {
        return uri != null && uri.IsAbsoluteUri && uri.Scheme == Uri.UriSchemeHttps &&
            uri.IsDefaultPort && uri.UserInfo.Length == 0 &&
            String.Equals(uri.Host, Host, StringComparison.OrdinalIgnoreCase);
    }

    private static bool IsTranslationPage(Uri uri)
    {
        return IsYoudao(uri) && uri.AbsolutePath == "/" && uri.Fragment == TranslationPath;
    }

    private static string SerializeForPage(string value)
    {
        var serializer = new JavaScriptSerializer { MaxJsonLength = Int32.MaxValue };
        return serializer.Serialize(value);
    }

    private static string BuildEmbeddedStyleScript(string serializedCss)
    {
        return "(function () { " +
            "if (window.top !== window || location.origin !== 'https://fanyi.youdao.com') return; " +
            "let style; " +
            "function sync() { " +
            "const root = document.documentElement; if (!root) return false; " +
            "if (location.pathname !== '/' || location.hash !== '#/TextTranslate') { " +
            "root.classList.remove('youdao-inline', 'youdao-result-only'); return true; } " +
            "if (!style) { style = document.createElement('style'); style.textContent = " + serializedCss + "; " +
            "(document.head || root).appendChild(style); } " +
            "root.classList.add('youdao-inline'); return true; } " +
            "if (!sync()) { const observer = new MutationObserver(function () { if (sync()) observer.disconnect(); }); " +
            "observer.observe(document, { childList: true }); } " +
            "window.addEventListener('hashchange', sync); })()";
    }

    private void NavigationStarting(object sender, CoreWebView2NavigationStartingEventArgs navigation)
    {
        Uri uri;
        if (!Uri.TryCreate(navigation.Uri, UriKind.Absolute, out uri) || !IsYoudao(uri)) {
            navigation.Cancel = true;
            status.Text = "此窗口仅打开有道翻译站内页面。";
            return;
        }
        currentNavigation = navigation.NavigationId;
    }

    private async void NavigationCompleted(object sender, CoreWebView2NavigationCompletedEventArgs navigation)
    {
        if (closing || sending || sourceText == null || navigation.NavigationId != currentNavigation)
            return;
        if (!navigation.IsSuccess) {
            if (navigation.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
                status.Text = "暂时打不开有道网页，请检查网络。";
            return;
        }
        if (!IsTranslationPage(view.Source)) {
            status.Text = "请在有道网页中打开文本翻译。";
            return;
        }

        sending = true;
        try {
            await FillForm(navigation.NavigationId);
        } catch (Exception) {
            if (!closing)
                status.Text = "请在有道网页中手动完成翻译。";
        } finally {
            sourceText = null;
            sending = false;
        }
    }

    private async Task FillForm(ulong navigationId)
    {
        string serialized = SerializeForPage(sourceText);
        string script = "(function () { " +
            "if (location.origin !== 'https://fanyi.youdao.com' || location.pathname !== '/' || " +
            "location.hash !== '#/TextTranslate') " +
            "return 'origin-changed'; return (" + formScript.Trim() + ")(" + serialized + ", " +
            (Embedded ? "true" : "false") + "); })()";
        status.Text = "正在等待有道翻译输入框…";

        // The page is a SPA. A waiting result has not inserted any text.
        for (int attempt = 0; attempt < 24; attempt++) {
            if (closing || navigationId != currentNavigation || !IsTranslationPage(view.Source))
                break;
            string result = await view.CoreWebView2.ExecuteScriptAsync(script);
            if (closing)
                return;
            if (result == "\"waiting\"") {
                await Task.Delay(350);
                continue;
            }
            if (result == "\"submitted\"") {
                if (Embedded)
                    status.Hide();
                else
                    status.Text = "已填写选区，译文将在有道网页内显示。";
            }
            else if (result == "\"too-long\"")
                status.Text = "本次选区超过网页长度限制，请选择较短的内容后重试。";
            else
                ShowEditorWithStatus("请在有道网页中手动完成翻译。");
            return;
        }
        if (!closing)
            ShowEditorWithStatus("未能找到有道翻译输入框，请在网页中手动完成翻译。");
    }

    private void ShowEditorWithStatus(string message)
    {
        if (Embedded) {
            status.Dock = DockStyle.Top;
            status.Height = 60;
        }
        status.Text = message;
        status.Show();
    }
}

internal static class NativeHost
{
    internal const int PopupStyle = unchecked((int)0x80000000);
    internal const int ChildStyles = 0x40000000 | 0x04000000 | 0x02000000; // CHILD, CLIPSIBLINGS, CLIPCHILDREN
    private const uint ProcessSnapshot = 0x00000002;
    private const uint RootAncestor = 2;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    private struct ProcessEntry
    {
        public uint Size, Usage, ProcessId;
        public UIntPtr DefaultHeap;
        public uint ModuleId, ThreadCount, ParentProcessId;
        public int Priority;
        public uint Flags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string Filename;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct Rect
    {
        public int Left, Top, Right, Bottom;
    }

    [DllImport("kernel32.dll", SetLastError = true)]
    private static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint processId);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool Process32First(IntPtr snapshot, ref ProcessEntry entry);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    private static extern bool Process32Next(IntPtr snapshot, ref ProcessEntry entry);

    [DllImport("kernel32.dll")]
    private static extern bool CloseHandle(IntPtr handle);

    [DllImport("kernel32.dll")]
    private static extern uint GetCurrentProcessId();

    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr window, out uint processId);

    [DllImport("user32.dll")]
    private static extern IntPtr GetAncestor(IntPtr window, uint flags);

    [DllImport("user32.dll")]
    private static extern IntPtr GetParent(IntPtr window);

    [DllImport("user32.dll")]
    private static extern bool GetClientRect(IntPtr window, out Rect bounds);

    [DllImport("user32.dll")]
    private static extern IntPtr GetWindowDpiAwarenessContext(IntPtr window);

    [DllImport("user32.dll")]
    private static extern IntPtr SetThreadDpiAwarenessContext(IntPtr context);

    internal static bool IsParentProcess(int expectedParent)
    {
        IntPtr snapshot = CreateToolhelp32Snapshot(ProcessSnapshot, 0);
        if (snapshot == new IntPtr(-1))
            return false;
        try {
            uint current = GetCurrentProcessId();
            var entry = new ProcessEntry { Size = (uint)Marshal.SizeOf(typeof(ProcessEntry)) };
            if (!Process32First(snapshot, ref entry))
                return false;
            do {
                if (entry.ProcessId == current)
                    return entry.ParentProcessId == (uint)expectedParent;
            } while (Process32Next(snapshot, ref entry));
            return false;
        } finally {
            CloseHandle(snapshot);
        }
    }

    internal static bool IsChildWindow(IntPtr window, int expectedOwner)
    {
        uint owner;
        if (GetWindowThreadProcessId(window, out owner) == 0 || owner != (uint)expectedOwner)
            return false;
        IntPtr root = GetAncestor(window, RootAncestor);
        return root != IntPtr.Zero && root != window;
    }

    internal static bool CheckAttachment(IntPtr window, IntPtr expectedParent)
    {
        return GetParent(window) == expectedParent;
    }

    internal static bool TryGetSize(IntPtr window, out Size size)
    {
        Rect bounds;
        if (GetClientRect(window, out bounds) && bounds.Right > bounds.Left && bounds.Bottom > bounds.Top) {
            size = new Size(bounds.Right - bounds.Left, bounds.Bottom - bounds.Top);
            return true;
        }
        size = Size.Empty;
        return false;
    }

    internal static void MatchDpi(IntPtr window)
    {
        try {
            IntPtr context = GetWindowDpiAwarenessContext(window);
            if (context != IntPtr.Zero)
                SetThreadDpiAwarenessContext(context);
        } catch (EntryPointNotFoundException) {
            // These functions were introduced in Windows 10 version 1607.
        }
    }
}
