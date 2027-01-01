using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.RegularExpressions;
using System.Windows.Forms;

namespace Feliratgyar
{
    /// A saját fájlok helye a felhőben: eredeti/<sorozat>/sSSeRR.<nyelv>.srt vagy eredeti/filmek/<cím>.<nyelv>.srt.
    /// A név képzése ugyanaz, mint a dobozokon (posta._slug, megosztas.film_slug), különben nem találnák meg.
    public static class Felho
    {
        public static string Slug(string s)
        {
            var b = new StringBuilder();
            foreach (char c in (s ?? "").Normalize(NormalizationForm.FormKD)) if (CharUnicodeInfo.GetUnicodeCategory(c) != UnicodeCategory.NonSpacingMark) b.Append(c);
            return Regex.Replace(b.ToString(), "[^A-Za-z0-9]+", "-").Trim('-').ToLowerInvariant();
        }
        static string Elso(string s, int n) { return s.Length > n ? s.Substring(0, n) : s; }
        /// A hely nyelv és mappa nélkül; "" ha a cím nem jó. resz == 0: film.
        public static string Hely(string cim, int evad, int resz)
        {
            if (resz <= 0) { string f = Slug(Elso(Regex.Replace(cim ?? "", "[\\\\/:*?\"<>|]", "").Trim().TrimEnd('.'), 80)); return f.Length >= 3 ? "filmek/" + f : ""; }
            string s = Elso(Slug(cim), 80);
            return s.Length >= 2 && s != "filmek" ? string.Format("{0}/s{1:00}e{2:00}", s, evad <= 0 ? 1 : evad, resz) : "";
        }

        const RegexOptions I = RegexOptions.IgnoreCase | RegexOptions.CultureInvariant;
        static readonly Regex Se = new Regex(@"s(\d{1,2})\s*[ ._-]?\s*e(\d{1,3})(?!\d)", I), Kereszt = new Regex(@"(?<!\d)(\d{1,2})x(\d{1,3})(?!\d)", I),
            Resz = new Regex(@"(?:episodio|episode|puntata|parte|folge|rész|resz|(?<![a-z])ep|(?<![a-z])e)\s*[ ._-]?\s*(\d{1,3})(?!\d)", I),
            Evad = new Regex(@"(?:stagione|season|staffel|évad|evad|serie|(?<![a-z])s)\s*[ ._-]?\s*(\d{1,2})(?!\d)", I), Elol = new Regex(@"(\d{1,2})\.?\s*(?:évad|evad|staffel|stagione)", I),
            Szemet = new Regex(@"[\[(]?(?<![a-z0-9])(?:(?:19|20)\d\d(?!\d)|\d{3,4}[pi](?![a-z])|web|webrip|web-?dl|hdtv|bluray|brrip|dvdrip|x26[45]|h\.?26[45]|hevc|ita|eng|aac|ac3|raiplay|mediaset)(?![a-z0-9]).*$", I);
        // „[S2E11] Squadra Mobile - Puntate intere Undicesima puntata”: a letöltött Mediaset-fájlok nevében elöl áll a rész, utána a sorozat
        static readonly Regex Toldalek = new Regex(@"\s*[-–|:_]*\s*(?<![a-z])(?:puntat[ae]\s+inter[ae]|episodi[oa]?\s+(?:completi|completo|interi|intero)|(?:prima|seconda|terza|quarta|quinta|sesta|settima|ottava|nona|decima|\w+esima|ultima)\s+puntata|(?:puntata|episodio)\s*\d+).*$", I);
        static string Mediaset(string t, Match m)
        {
            string u = t.Substring(m.Index + m.Length); var z = Regex.Match(u, @"^\s*[\])]"); string v = Toldalek.Replace(u, "");
            if (!z.Success && v == u) return "";                   // „S01E03 - A rész címe”: itt a sorozat a mappa neve
            v = v.TrimStart(' ', ']', ')', '-', '–', '_', '.');
            if (v.Length > 0 && !Toldalek.IsMatch(u)) v = Regex.Split(v, @"\s+[-–]\s+")[0];
            return Tiszta(v);
        }
        static string Tiszta(string s)
        {
            s = Regex.Replace(Regex.Replace(s, @"[._]+", " "), @"\s+", " ").Trim(' ', '-', '–', '(', '[', ',');
            var m = Szemet.Match(s); if (m.Success && m.Index > 0) s = s.Substring(0, m.Index);
            return s.Trim(' ', '-', '–', '(', '[', ',');
        }
        /// Cím, évad és rész a fájl és a mappa nevéből; csak javaslat, a felhasználó javíthatja.
        public static void Kitalal(string ut, out string cim, out int evad, out int resz)
        {
            string t = Path.GetFileNameWithoutExtension(ut), mappa = "", felette = ""; evad = resz = 0; string elotte = null;
            try { var d = Directory.GetParent(ut); if (d != null && d.Parent != null) { mappa = d.Name; if (d.Parent.Parent != null) felette = d.Parent.Name; } } catch (Exception) { }
            var m = Se.Matches(t).Cast<Match>().LastOrDefault() ?? Kereszt.Matches(t).Cast<Match>().LastOrDefault();
            if (m != null) { evad = int.Parse(m.Groups[1].Value); resz = int.Parse(m.Groups[2].Value); elotte = t.Substring(0, m.Index); }
            else
            {
                var r = Resz.Matches(t).Cast<Match>().LastOrDefault() ?? Regex.Matches(t, @"(?:^|[ ._-])(\d{1,3}|(?<=[ ._-])0\d)$").Cast<Match>().LastOrDefault(x => x.Index == 0 || x.Groups[1].Value.StartsWith("0"));
                if (r != null)
                {
                    resz = int.Parse(r.Groups[1].Value); elotte = t.Substring(0, r.Index);
                    foreach (var h in new[] { t, mappa }) { var e = Evad.Match(h); if (!e.Success) e = Elol.Match(h); if (e.Success) { evad = int.Parse(e.Groups[1].Value); if (h == t && e.Index < elotte.Length) elotte = t.Substring(0, e.Index); break; } }
                }
            }
            if (resz == 0) { evad = 0; cim = Tiszta(t); return; }
            if (evad == 0) evad = 1;
            cim = Tiszta(elotte);
            if (m != null && Slug(cim).Length < 2) cim = Mediaset(t, m);
            if (Slug(cim).Length < 2) { cim = Tiszta(Elol.Replace(Evad.Replace(mappa, ""), "")); if (Slug(cim).Length < 2) cim = Tiszta(felette); }
        }
    }

    /// A feltöltés előtti ellenőrzés: melyik sorozat vagy film, hányadik évad és rész.
    class FelhoAblak : Form
    {
        readonly DataGridView racs = new DataGridView { Dock = DockStyle.Fill, AllowUserToAddRows = false, AllowUserToDeleteRows = false, AllowUserToResizeRows = false, RowHeadersVisible = false, AutoSizeColumnsMode = DataGridViewAutoSizeColumnsMode.Fill, SelectionMode = DataGridViewSelectionMode.CellSelect, EditMode = DataGridViewEditMode.EditOnEnter, BackgroundColor = SystemColors.Window };
        readonly List<Tetel> t;
        public FelhoAblak(List<Tetel> tetelek, Font f)
        {
            t = tetelek; Text = "Feltöltés a felhőbe – ellenőrzés"; Font = f; ClientSize = new Size(820, 420); MinimumSize = new Size(620, 320); StartPosition = FormStartPosition.CenterParent; ShowInTaskbar = false; MinimizeBox = false;
            var r = new TableLayoutPanel { Dock = DockStyle.Fill, RowCount = 4, ColumnCount = 3, Padding = new Padding(8) };
            r.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize)); r.ColumnStyles.Add(new ColumnStyle(SizeType.Percent, 100)); r.ColumnStyles.Add(new ColumnStyle(SizeType.AutoSize));
            r.RowStyles.Add(new RowStyle(SizeType.AutoSize)); r.RowStyles.Add(new RowStyle(SizeType.AutoSize)); r.RowStyles.Add(new RowStyle(SizeType.Percent, 100)); r.RowStyles.Add(new RowStyle(SizeType.AutoSize));
            var l = new Label { AutoSize = true, Margin = new Padding(3, 3, 3, 8), Text = "A címet úgy írd, ahogy a dobozon, a műsor listájában szerepel. Filmnél a Rész maradjon üres." }; r.Controls.Add(l, 0, 0); r.SetColumnSpan(l, 3);
            var mind = new TextBox { Dock = DockStyle.Fill, Text = t[0].Cim };
            var gomb = new Button { Text = "Beírás mindhez", AutoSize = true }; gomb.Click += (s, e) => { racs.EndEdit(); foreach (DataGridViewRow x in racs.Rows) x.Cells[1].Value = mind.Text.Trim(); };
            if (t.Count > 1) { r.Controls.Add(new Label { Text = "Közös cím", AutoSize = true, Margin = new Padding(3, 7, 6, 3) }, 0, 1); r.Controls.Add(mind, 1, 1); r.Controls.Add(gomb, 2, 1); }
            foreach (var o in new[] { "Fájl", "Sorozat vagy film címe", "Évad", "Rész", "Helye a felhőben" }) racs.Columns[racs.Columns.Add(o, o)].SortMode = DataGridViewColumnSortMode.NotSortable;
            float[] sz = { 32, 30, 8, 8, 30 }; for (int i = 0; i < 5; i++) racs.Columns[i].FillWeight = sz[i];
            racs.Columns[0].ReadOnly = racs.Columns[4].ReadOnly = true;
            foreach (var x in t) racs.Rows.Add(x.Nev, x.Cim, x.Resz > 0 ? x.Evad.ToString() : "", x.Resz > 0 ? x.Resz.ToString() : "", "");
            racs.CellValueChanged += (s, e) => { if (e.RowIndex >= 0 && e.ColumnIndex != 4) Hely(e.RowIndex); };
            for (int i = 0; i < t.Count; i++) Hely(i);
            r.Controls.Add(racs, 0, 2); r.SetColumnSpan(racs, 3);
            var g = new FlowLayoutPanel { AutoSize = true, Dock = DockStyle.Fill, FlowDirection = FlowDirection.RightToLeft };
            var megse = new Button { Text = "Mégse", AutoSize = true, DialogResult = DialogResult.Cancel }; var jo = new Button { Text = "Várólistára", AutoSize = true }; jo.Click += (s, e) => Kesz();
            g.Controls.Add(megse); g.Controls.Add(jo); r.Controls.Add(g, 0, 3); r.SetColumnSpan(g, 3);
            Controls.Add(r); CancelButton = megse;
        }
        string Cella(int i, int o) { return Convert.ToString(racs.Rows[i].Cells[o].Value).Trim(); }
        string Szamol(int i, out int evad, out int resz)
        {
            evad = resz = 0; string e = Cella(i, 2), r = Cella(i, 3);
            if (r != "" && (!int.TryParse(r, out resz) || resz < 1 || resz > 999) || r != "" && e != "" && (!int.TryParse(e, out evad) || evad < 1 || evad > 99)) return "";
            return Felho.Hely(Cella(i, 1), evad, resz);
        }
        void Hely(int i) { int a, b; string h = Szamol(i, out a, out b); racs.Rows[i].Cells[4].Value = h == "" ? "✗ javítandó" : h; }
        void Kesz()
        {
            racs.EndEdit(); var volt = new Dictionary<string, int>();
            for (int i = 0; i < t.Count; i++)
            {
                int a, b; string h = Szamol(i, out a, out b), baj = "";
                if (h == "") baj = "Hiányzik vagy hibás a cím, az évad vagy a rész ennél a fájlnál:\n" + t[i].Nev;
                else if (volt.ContainsKey(h)) baj = "Két fájl ugyanoda kerülne (" + h + "):\n" + t[volt[h]].Nev + "\n" + t[i].Nev;
                if (baj != "") { racs.CurrentCell = racs.Rows[i].Cells[1]; MessageBox.Show(this, baj, "Feliratgyár", MessageBoxButtons.OK, MessageBoxIcon.Warning); return; }
                volt[h] = i; t[i].Cim = Cella(i, 1); t[i].Evad = b > 0 ? Math.Max(1, a) : 0; t[i].Resz = b; t[i].Felho = h;
            }
            DialogResult = DialogResult.OK;
        }
    }
}
