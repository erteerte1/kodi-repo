using System;
using System.Collections.Generic;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Net;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;
[assembly: AssemblyTitle("Feliratgyár")]
[assembly: AssemblyProduct("Feliratgyár")]
[assembly: System.Runtime.Versioning.TargetFramework(".NETFramework,Version=v4.8", FrameworkDisplayName = ".NET Framework 4.8")]
[assembly: AssemblyVersion("1.6.1.0")]

namespace Feliratgyar
{
    class Ablak : Form
    {
        const string RUN = @"Software\Microsoft\Windows\CurrentVersion\Run";
        Beallitas b = Beallitas.Betolt(); Motor motor; readonly AutoResetEvent ebreszt = new AutoResetEvent(false);
        readonly Varolista sor = new Varolista();
        readonly ListBox lista = new ListBox { Dock = DockStyle.Fill, IntegralHeight = false, HorizontalScrollbar = true }; List<Tetel> latott = new List<Tetel>();
        readonly NotifyIcon talca = new NotifyIcon(); bool kilep; volatile bool dolgozik; string utolsoHiba = "";
        readonly Label allapot = new Label { Dock = DockStyle.Fill, AutoEllipsis = true, TextAlign = ContentAlignment.MiddleLeft };
        readonly TextBox naplo = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Dock = DockStyle.Fill, BackColor = SystemColors.Window };
        readonly TextBox elo = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical, Dock = DockStyle.Fill, BackColor = SystemColors.Window };
        readonly ProgressBar csik = new ProgressBar { Dock = DockStyle.Fill, Height = 18 };
        Button allj, szunet; ToolStripItem szunetMenu;
        static readonly string[,] Nyelvek = { { "olasz", "it" }, { "angol", "en" }, { "francia", "fr" }, { "német", "de" }, { "spanyol", "es" }, { "portugál", "pt" }, { "holland", "nl" }, { "lengyel", "pl" }, { "cseh", "cs" }, { "szlovák", "sk" }, { "szlovén", "sl" }, { "horvát", "hr" }, { "szerb", "sr" }, { "román", "ro" }, { "svéd", "sv" }, { "dán", "da" }, { "norvég", "no" }, { "finn", "fi" }, { "izlandi", "is" }, { "orosz", "ru" }, { "ukrán", "uk" }, { "magyar", "hu" }, { "(felismeri magától)", "" } };
        readonly ComboBox nyelv = new ComboBox { DropDownStyle = ComboBoxStyle.DropDownList, Dock = DockStyle.Fill };
        readonly CheckBox feltolt = new CheckBox { Text = "Feltöltés a felhőbe is, hogy a dobozok lefordítsák (hozzáadáskor megmutatja a címet és a részt)", AutoSize = true, Margin = new Padding(3, 6, 3, 0) };
        readonly TextBox link = new TextBox { Dock = DockStyle.Fill };
        readonly TextBox kulcs = Mezo(), tarolo = Mezo(), whisper = Mezo(), ffmpeg = Mezo(), modell = Mezo(), extra = Mezo();
        readonly CheckBox indul = new CheckBox { Text = "Induljon a Windowszal (a tálcán, a háttérben)", AutoSize = true };
        static TextBox Mezo() { return new TextBox { Dock = DockStyle.Fill }; }
        readonly bool rejtve;

        public Ablak(bool rejtve)
        {
            this.rejtve = rejtve;
            Text = "Feliratgyár 1.6.1"; Font = new Font("Segoe UI", 9.5f); AutoScaleMode = AutoScaleMode.Font; ClientSize = new Size(800, 740); MinimumSize = new Size(640, 620); StartPosition = FormStartPosition.CenterScreen;
            Icon = Ikon(); talca.Icon = Icon; talca.Text = "Feliratgyár"; talca.Visible = true;
            talca.DoubleClick += (s, e) => Mutat();
            var menu = new ContextMenuStrip(); menu.Items.Add("Megnyitás", null, (s, e) => Mutat()); szunetMenu = menu.Items.Add("Szünet", null, (s, e) => Szunet()); menu.Items.Add("Kilépés", null, (s, e) => { kilep = true; Close(); Application.Exit(); }); talca.ContextMenuStrip = menu;

            var fulek = new TabControl { Dock = DockStyle.Fill }; var f1 = new TabPage("Munka") { Padding = new Padding(8) }; var f2 = new TabPage("Beállítások") { Padding = new Padding(8) };
            fulek.TabPages.Add(f1); fulek.TabPages.Add(f2); Controls.Add(fulek);

            var r = Racs(13, 4); r.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100)); r.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize)); r.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize)); r.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            r.RowStyles.Add(new RowStyle(SizeType.Absolute, 36)); r.RowStyles.Add(new RowStyle(SizeType.Absolute, 26)); r.RowStyles.Add(new RowStyle(SizeType.AutoSize)); r.RowStyles.Add(new RowStyle(SizeType.Percent, 60)); r.RowStyles.Add(new RowStyle(SizeType.AutoSize)); r.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            r.RowStyles.Add(new RowStyle(SizeType.AutoSize)); r.RowStyles.Add(new RowStyle(SizeType.Percent, 40)); for (int i = 0; i < 5; i++) r.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            Action<Control, int> szeles = (c, n) => { r.Controls.Add(c, 0, n); r.SetColumnSpan(c, 4); };
            Func<string, Label> cim = t => new Label { Text = t, AutoSize = true, Margin = new Padding(3, 8, 3, 2) };
            allj = Gomb("Leállítás", () => { if (MessageBox.Show(this, "Leállítsam a mostani leírást? Az eddig elkészült rész elvész.\n\nHa később folytatnád, inkább a Szünet gombot nyomd meg.", "Feliratgyár", MessageBoxButtons.YesNo, MessageBoxIcon.Question) == DialogResult.Yes) motor.Megallit(); }); allj.Enabled = false; szunet = Gomb("Szünet", Szunet);
            r.Controls.Add(allapot, 0, 0); r.Controls.Add(szunet, 1, 0); r.Controls.Add(allj, 2, 0); r.Controls.Add(Gomb("Keresés most", () => ebreszt.Set()), 3, 0);
            szeles(csik, 1); szeles(cim("Az eddig elkészült felirat"), 2); szeles(elo, 3); szeles(cim("Várólista"), 4);
            var lr = Racs(1, 2); lr.AutoSize = true; lista.MinimumSize = new Size(0, 80); lr.Margin = new Padding(0); lr.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100)); lr.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize)); lr.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            var lg = new FlowLayoutPanel { Dock = DockStyle.Fill, AutoSize = true, FlowDirection = FlowDirection.TopDown, Margin = new Padding(0) };
            foreach (var g in new[] { Gomb("Fel", () => { var t = Kijelolt(); if (t != null) sor.Mozdit(t, -1); }), Gomb("Le", () => { var t = Kijelolt(); if (t != null) sor.Mozdit(t, 1); }), Gomb("Újra", () => { var t = Kijelolt(); if (t != null && t.Hiba != "") { sor.Ujra(t); ebreszt.Set(); } }), Gomb("Törlés", Kivesz) }) { g.MinimumSize = new Size(76, 0); g.Margin = new Padding(3, 0, 3, 2); lg.Controls.Add(g); }
            lista.KeyDown += (s, e) => { if (e.KeyCode == Keys.Delete) Kivesz(); };
            lr.Controls.Add(lista, 0, 0); lr.Controls.Add(lg, 1, 0); szeles(lr, 5);
            szeles(cim("Napló"), 6); szeles(naplo, 7);
            szeles(cim("RaiPlay- vagy STVR-műsor linkje"), 8);
            r.Controls.Add(link, 0, 9); r.SetColumnSpan(link, 2);
            r.Controls.Add(Gomb("Leírás", () => { if (link.Text.Trim() == "") return; string l = link.Text.Trim(); link.Text = ""; Sorba(new[] { new Tetel { Link = true, Ut = l } }); }), 2, 9);
            r.Controls.Add(Gomb("Kész feliratok", () => { Directory.CreateDirectory(Beallitas.Kesz); System.Diagnostics.Process.Start(Beallitas.Kesz); }), 3, 9);
            szeles(cim("Saját videó vagy hangfájl: válaszd ki a műsor nyelvét, majd húzd az ablakra a fájlt, akár többet vagy egész mappát"), 10);
            for (int i = 0; i < Nyelvek.GetLength(0); i++) { nyelv.Items.Add(Nyelvek[i, 0]); if (Nyelvek[i, 1] == b.Nyelv) nyelv.SelectedIndex = i; }
            if (nyelv.SelectedIndex < 0) nyelv.SelectedIndex = 0;
            nyelv.SelectedIndexChanged += (s, e) => { b.Nyelv = Nyelvek[nyelv.SelectedIndex, 1]; try { b.Ment(); } catch (Exception) { } };
            r.Controls.Add(nyelv, 0, 11); r.SetColumnSpan(nyelv, 2);
            var valaszt = Gomb("Fájl kiválasztása…", () => { using (var d = new OpenFileDialog { Multiselect = true, Filter = "Videó és hang|*.mp4;*.mkv;*.ts;*.m2ts;*.avi;*.mov;*.webm;*.m4v;*.mpg;*.mpeg;*.wmv;*.flv;*.mp3;*.m4a;*.aac;*.ac3;*.wav;*.flac;*.ogg;*.opus|Minden fájl|*.*" }) if (d.ShowDialog(this) == DialogResult.OK) Fajlok(d.FileNames); });
            r.Controls.Add(valaszt, 2, 11); r.SetColumnSpan(valaszt, 2);
            szeles(feltolt, 12); feltolt.Checked = b.Feltolt;
            feltolt.CheckedChanged += (s, e) =>
            {
                if (feltolt.Checked && b.KulcsVedett == "") { feltolt.Checked = false; MessageBox.Show(this, "Ehhez előbb add meg a GitHub-kulcsot a Beállításokban.", "Feliratgyár", MessageBoxButtons.OK, MessageBoxIcon.Information); return; }
                b.Feltolt = feltolt.Checked; try { b.Ment(); } catch (Exception) { }
            };
            AllowDrop = true;
            DragEnter += (s, e) => e.Effect = e.Data.GetDataPresent(DataFormats.FileDrop) ? DragDropEffects.Copy : DragDropEffects.None;
            DragDrop += (s, e) => { var u = e.Data.GetData(DataFormats.FileDrop) as string[]; Ui(() => Fajlok(u)); };
            f1.Controls.Add(r);

            var q = Racs(9, 3); q.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize)); q.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100)); q.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            kulcs.UseSystemPasswordChar = true;
            Sor(q, 0, "GitHub-kulcs", kulcs, null); Sor(q, 1, "Privát tároló", tarolo, null); Sor(q, 2, "Whisper", whisper, "faster-whisper-xxl.exe|*.exe"); Sor(q, 3, "ffmpeg", ffmpeg, "ffmpeg.exe|*.exe"); Sor(q, 4, "Modell", modell, null); Sor(q, 5, "Whisper-kapcsolók", extra, null);
            q.RowStyles.Add(new RowStyle(SizeType.AutoSize)); q.RowStyles.Add(new RowStyle(SizeType.AutoSize)); q.RowStyles.Add(new RowStyle(SizeType.Percent, 100));
            q.Controls.Add(indul, 1, 6); q.Controls.Add(Gomb("Mentés és kapcsolat ellenőrzése", Ment), 1, 7);
            f2.Controls.Add(q);
            kulcs.Text = b.Kulcs; tarolo.Text = b.Tarolo; whisper.Text = b.Whisper; ffmpeg.Text = b.Ffmpeg; modell.Text = b.Modell; extra.Text = b.Extra; indul.Checked = Indul();

            FormClosing += (s, e) => { if (!kilep && e.CloseReason == CloseReason.UserClosing && (b.KulcsVedett != "" || dolgozik)) { e.Cancel = true; Hide(); talca.ShowBalloonTip(4000, "Feliratgyár", "A háttérben tovább figyelek. Kilépés: jobb gomb a tálcaikonon.", ToolTipIcon.Info); } };
            FormClosed += (s, e) => { motor.Megszakit(); ebreszt.Set(); talca.Visible = false; };
            Uj(b);
            Ir(b.Whisper == "" ? "A Whispert nem találom – a Beállításokban add meg, hol van." : "Whisper: " + b.Whisper);
            Ir(b.Ffmpeg == "" ? "Az ffmpeget nem találom – a Beállításokban add meg, hol van." : "ffmpeg: " + b.Ffmpeg);
            sor.Valtozott = () => Ui(Frissit); motor.Szunet = sor.Szunet; motor.Elobb = () => sor.Van;
            var h = Handle;                                         // rejtett induláskor is legyen hova üzenni
            Frissit(); Motor.Takarit();
            new Thread(Munka) { IsBackground = true }.Start();
        }
        protected override void SetVisibleCore(bool v) { base.SetVisibleCore(v && !(rejtve && !mutatva)); }
        bool mutatva;
        void Mutat() { mutatva = true; Show(); WindowState = FormWindowState.Normal; TopMost = true; Activate(); TopMost = false; }
        public void Elohoz(Action kesz) { Ui(() => { Mutat(); kesz(); }); }

        static TableLayoutPanel Racs(int sor, int oszlop) { return new TableLayoutPanel { Dock = DockStyle.Fill, RowCount = sor, ColumnCount = oszlop }; }
        static Button Gomb(string t, Action a) { var g = new Button { Text = t, AutoSize = true }; g.Click += (s, e) => a(); return g; }
        void Sor(TableLayoutPanel q, int n, string cim, TextBox m, string szuro)
        {
            q.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            q.Controls.Add(new Label { Text = cim, AutoSize = true, Margin = new Padding(3, 7, 10, 3) }, 0, n); q.Controls.Add(m, 1, n);
            if (szuro != null) q.Controls.Add(Gomb("Tallózás…", () => { using (var d = new OpenFileDialog { Filter = szuro }) if (d.ShowDialog(this) == DialogResult.OK) m.Text = d.FileName; }), 2, n);
        }
        static Icon Ikon()
        {
            var k = new Bitmap(32, 32);
            using (var g = Graphics.FromImage(k)) { g.Clear(Color.FromArgb(24, 78, 119)); g.FillRectangle(Brushes.White, 5, 17, 22, 4); g.FillRectangle(Brushes.Gold, 9, 24, 14, 4); }
            return Icon.FromHandle(k.GetHicon());
        }
        static bool Indul() { try { using (var k = Registry.CurrentUser.OpenSubKey(RUN)) return k != null && k.GetValue("Feliratgyar") != null; } catch (Exception) { return false; } }

        void Uj(Beallitas uj) { b = uj; motor = new Motor(uj) { Naplo = Ir, Elo = x => Ui(() => { if (x == null) elo.Clear(); else elo.AppendText(x + Environment.NewLine); }), Halad = n => Ui(() => { csik.Value = Math.Max(0, Math.Min(100, n)); allj.Enabled = n >= 0; Text = (n >= 0 ? n + "% – " : "") + "Feliratgyár 1.6.1"; }), Allapot = s => Ui(() => { allapot.Text = s == "" ? "Figyelek…" : s; string t = "Feliratgyár – " + allapot.Text; talca.Text = t.Length > 60 ? t.Substring(0, 60) : t; }) }; }
        void Ment()
        {
            var u = Beallitas.Betolt(); u.Kulcs = kulcs.Text; u.Tarolo = tarolo.Text.Trim(); u.Whisper = whisper.Text.Trim(); u.Ffmpeg = ffmpeg.Text.Trim(); u.Extra = extra.Text.Trim(); u.Modell = modell.Text.Trim() == "" ? "medium" : modell.Text.Trim();
            if (u.Modell.IndexOfAny(new[] { ' ', '"' }) >= 0) { MessageBox.Show(this, "A modell neve egyetlen szó legyen, például: medium", Text); return; }
            try
            {
                u.Ment();
                using (var k = Registry.CurrentUser.CreateSubKey(RUN)) if (indul.Checked) k.SetValue("Feliratgyar", "\"" + Application.ExecutablePath + "\" --talca"); else k.DeleteValue("Feliratgyar", false);
                motor.B = u; b = u; utolsoHiba = "";
                Cursor = Cursors.WaitCursor; new GitHub(u).Ellenoriz(); Cursor = Cursors.Default;
                MessageBox.Show(this, "Minden rendben: elérem a privát tárolót.", Text, MessageBoxButtons.OK, MessageBoxIcon.Information); ebreszt.Set();
            }
            catch (Exception x) { Cursor = Cursors.Default; MessageBox.Show(this, "A beállításokat elmentettem, de: " + x.Message, Text, MessageBoxButtons.OK, MessageBoxIcon.Warning); }
        }
        Tetel Kijelolt() { int i = lista.SelectedIndex; return i >= 0 && i < latott.Count ? latott[i] : null; }
        void Kivesz()
        {
            var t = Kijelolt(); if (t == null) return;
            if (!sor.Torol(t)) MessageBox.Show(this, "Ez éppen készül. A megállításához a Leállítás gombot használd.", "Feliratgyár", MessageBoxButtons.OK, MessageBoxIcon.Information);
        }
        void Frissit()
        {
            var k = Kijelolt(); int hol = lista.SelectedIndex; var most = sor.Most; bool all = sor.Szunet; latott = sor.Mind();
            lista.BeginUpdate(); lista.Items.Clear();
            foreach (var t in latott) lista.Items.Add((t == most ? "▶ " : t.Hiba != "" ? "✗ " : "    ") + t.Nev + (t.Link ? "" : "  (" + t.NyelvNev + ")") + (t.Felho == "" ? "" : "  → " + t.Felho) + (t == most ? " – készül" : t.Hiba != "" ? " – nem sikerült: " + t.Hiba : ""));
            hol = k != null && latott.Contains(k) ? latott.IndexOf(k) : Math.Min(hol, latott.Count - 1); lista.SelectedIndex = hol;
            lista.EndUpdate();
            szunet.Text = all ? "Folytatás" : "Szünet"; szunetMenu.Text = szunet.Text;
        }
        void Szunet()
        {
            bool all = !sor.Szunet; sor.Szunet = all;
            Ir(all ? "Szünet. A Folytatás gombig semmi nem indul el; közben ki is léphetsz, vagy kikapcsolhatod a gépet." : "Folytatás.");
            szunet.Enabled = false;                                 // a folyamat leállítása pár másodperc is lehet
            new Thread(() => { motor.Szunet = all; ebreszt.Set(); Ui(() => szunet.Enabled = true); }) { IsBackground = true }.Start();
        }
        void Sorba(ICollection<Tetel> t)
        {
            int n = sor.Hozzaad(t);
            Ir(n == 0 ? "Már rajta van a várólistán." : (n == 1 && t.Count == 1 ? "A várólistára került: " + t.First().Nev : n + " fájl került a várólistára.") + (sor.Szunet ? " Most szünet van, a Folytatás gomb indítja." : ""));
            ebreszt.Set();
        }
        void Fajlok(string[] utak)
        {
            if (utak == null || utak.Length == 0) return;
            string ny = Nyelvek[nyelv.SelectedIndex, 1], nev = nyelv.Text; bool mappa = utak.Any(Directory.Exists);
            Cursor = Cursors.WaitCursor; List<string> f; try { f = Varolista.Kibont(utak); } finally { Cursor = Cursors.Default; }
            if (f.Count == 0) { Ir("Ebben a mappában nem találtam videó- vagy hangfájlt."); return; }
            if (mappa && MessageBox.Show(this, f.Count + " videó- vagy hangfájlt találtam (almappákkal együtt).\n\nMindet a várólistára tegyem? Nyelv: " + nev, "Feliratgyár", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return;
            var t = f.Select(x => new Tetel { Ut = x, Nyelv = ny, NyelvNev = nev }).ToList();
            if (feltolt.Checked)
            {
                if (ny == "" || ny == "hu") { MessageBox.Show(this, ny == "" ? "A feltöltéshez válaszd ki a műsor nyelvét, mert a fordítónak tudnia kell." : "Magyar műsort nem kell lefordítani, ezért nem töltöm fel. Vedd ki a pipát, ha csak a leirat kell.", "Feliratgyár", MessageBoxButtons.OK, MessageBoxIcon.Information); return; }
                foreach (var x in t) Felho.Kitalal(x.Ut, out x.Cim, out x.Evad, out x.Resz);
                using (var a = new FelhoAblak(t, Font)) if (a.ShowDialog(this) != DialogResult.OK) return;
            }
            Sorba(t);
        }
        void Ui(Action a) { try { if (IsHandleCreated && !IsDisposed) BeginInvoke(a); } catch (InvalidOperationException) { } }
        void Ir(string s)
        {
            string t = DateTime.Now.ToString("MM.dd. HH:mm  ") + s;
            try { Directory.CreateDirectory(Beallitas.Mappa); File.AppendAllText(Path.Combine(Beallitas.Mappa, "naplo.txt"), t + Environment.NewLine); } catch (Exception) { }
            if (IsHandleCreated) Ui(() => naplo.AppendText(t + Environment.NewLine)); else naplo.AppendText(t + Environment.NewLine);
        }
        void Buborek(string s) { Ui(() => talca.ShowBalloonTip(6000, "Feliratgyár", s, ToolTipIcon.Info)); }

        void Munka()
        {
            while (!motor.Leall)
            {
                if (motor.Szunet) { motor.Allapot("Szünetel – a Folytatás gombbal indul újra."); ebreszt.WaitOne(); continue; }
                var p = sor.Kovetkezo();
                if (p != null)
                {
                    dolgozik = true;
                    try { string ki = p.Srt != "" && File.Exists(p.Srt) ? p.Srt : p.Link ? motor.Proba(p.Ut) : motor.Fajl(p.Ut, p.Nyelv, p.Felho == "" ? "" : p.Cim + (p.Resz > 0 ? string.Format(" S{0:00}E{1:00}", p.Evad, p.Resz) : ""));
                        if (p.Felho != "")
                        {
                            sor.Megvan(p, ki);                      // ha a feltöltés nem sikerül, a leírást ne kelljen megismételni
                            try { motor.Feltolt(ki, p.Felho, p.Nyelv, p.Cim + (p.Resz > 0 ? " S" + p.Evad + "E" + p.Resz : "")); }
                            catch (Hiba x) { throw new Hiba("A felirat elkészült, de a feltöltés nem sikerült (az Újra gomb csak a feltöltést ismétli). " + x.Message); }
                        }
                        sor.Vege(p, null); Buborek("Elkészült: " + Path.GetFileName(ki)); }
                    catch (Leallitva) { return; }
                    catch (Szunetel) { sor.Vege(p, ""); }
                    catch (Megallitva x) { sor.Vege(p, null); Ir(x.Message + " Lekerült a várólistáról: " + p.Nev); }
                    catch (Exception x) { sor.Vege(p, x.Message); Ir("Nem sikerült: " + p.Nev + " – " + x.Message); }
                    finally { dolgozik = false; }
                    continue;
                }
                if (b.KulcsVedett != "")
                    try { int n = motor.Kor(); utolsoHiba = ""; if (n > 0) Buborek(n + " felirat elkészült."); }
                    catch (Exception x) { if (x.Message != utolsoHiba) Ir(utolsoHiba = x.Message); }
                if (sor.Van || motor.Szunet) continue;
                motor.Allapot(b.KulcsVedett == "" ? "Még nincs GitHub-kulcs, addig csak a lenti linkek és saját fájlok működnek." : "");
                ebreszt.WaitOne(b.Percenkent * 60000);
            }
        }
    }

    static class Indito
    {
        [STAThread]
        static int Main(string[] a)
        {
            ServicePointManager.SecurityProtocol |= SecurityProtocolType.Tls12; ServicePointManager.DefaultConnectionLimit = 10;
            if (a.Length > 0 && a[0] == "--egyszer")               // egyetlen kör ablak nélkül (ellenőrzéshez)
            {
                var m = new Motor(Beallitas.Betolt()) { Naplo = Console.WriteLine };
                try { if (a.Length > 2) m.Fajl(a[1], a[2] == "-" ? "" : a[2]); else if (a.Length > 1) m.Proba(a[1]); else m.Kor(); return 0; } catch (Hiba x) { Console.WriteLine("HIBA: " + x.Message); return 1; }
            }
            Application.EnableVisualStyles(); Application.SetCompatibleTextRenderingDefault(false);
            Application.ThreadException += (o, e) => Baj(e.Exception);
            AppDomain.CurrentDomain.UnhandledException += (o, e) => Baj(e.ExceptionObject as Exception);
            try
            {
                bool elso, uj; var mx = new Mutex(true, "Feliratgyar_egy_peldany", out elso);
                var hivas = new EventWaitHandle(false, EventResetMode.AutoReset, "Feliratgyar_mutasd", out uj);
                var valasz = new EventWaitHandle(false, EventResetMode.AutoReset, "Feliratgyar_latom", out uj);
                if (!elso)
                {
                    valasz.Reset(); hivas.Set();                    // a már futó példány ablaka jöjjön elő
                    if (valasz.WaitOne(5000)) return 0;
                    if (MessageBox.Show("A Feliratgyár már fut a háttérben, de nem válaszol.\n\nLeállítsam, és elindítsam újra?", "Feliratgyár", MessageBoxButtons.YesNo, MessageBoxIcon.Question) != DialogResult.Yes) return 0;
                    var en = System.Diagnostics.Process.GetCurrentProcess();
                    foreach (var p in System.Diagnostics.Process.GetProcessesByName(en.ProcessName)) if (p.Id != en.Id) { p.Kill(); p.WaitForExit(5000); }
                    try { mx.WaitOne(3000); } catch (AbandonedMutexException) { }
                }
                var ablak = new Ablak(a.Length > 0 && a[0] == "--talca");
                new Thread(() => { while (true) { hivas.WaitOne(); ablak.Elohoz(() => valasz.Set()); } }) { IsBackground = true }.Start();
                Application.Run(ablak);
                GC.KeepAlive(mx);
            }
            catch (Exception x) { Baj(x); return 1; }
            return 0;
        }
        static void Baj(Exception x)
        {
            string s = x == null ? "Ismeretlen hiba" : x.ToString();
            try { Directory.CreateDirectory(Beallitas.Mappa); File.AppendAllText(Path.Combine(Beallitas.Mappa, "hiba.txt"), DateTime.Now + "  " + s + Environment.NewLine); } catch (Exception) { }
            MessageBox.Show("Hiba történt. Ezt küldd el képen vagy szövegként:\n\n" + (s.Length > 1200 ? s.Substring(0, 1200) : s), "Feliratgyár", MessageBoxButtons.OK, MessageBoxIcon.Error);
        }
    }
}
