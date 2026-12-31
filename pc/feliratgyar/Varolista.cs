using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;

namespace Feliratgyar
{
    /// A saját fájlok és linkek várólistája. Minden változás lemezre kerül, így kilépés vagy újraindítás után is megmarad.
    public class Tetel
    {
        public string Ut = "", Nyelv = "", NyelvNev = "", Hiba = ""; public bool Link;
        public string Felho = "", Cim = "", Srt = ""; public int Evad, Resz;   // Felho: a helye a felhőben (üres: nem kell feltölteni); Srt: a már kész, de még fel nem töltött felirat
        public string Nev { get { return Link ? Ut : Path.GetFileName(Ut); } }
        public bool Ugyanaz(Tetel t) { return Link == t.Link && string.Equals(Ut, t.Ut, StringComparison.OrdinalIgnoreCase); }
    }

    public class Varolista
    {
        public class Adat { public bool Szunet; public List<Tetel> Tetelek = new List<Tetel>(); }
        readonly object zar = new object(); Adat a = new Adat(); Tetel most;
        public Action Valtozott = () => { };
        static string Hol { get { return Path.Combine(Beallitas.Mappa, "varolista.json"); } }

        public Varolista()
        {
            foreach (var f in new[] { Hol, Hol + ".uj" })
                try { var x = new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Deserialize<Adat>(File.ReadAllText(f)); if (x != null && x.Tetelek != null) { a = x; a.Tetelek.RemoveAll(t => t == null || string.IsNullOrEmpty(t.Ut)); break; } } catch (Exception) { }
        }
        void Ment()
        {
            try
            {
                Directory.CreateDirectory(Beallitas.Mappa);
                File.WriteAllText(Hol + ".uj", new JavaScriptSerializer { MaxJsonLength = int.MaxValue }.Serialize(a));
                File.Copy(Hol + ".uj", Hol, true);
            }
            catch (Exception) { }
        }
        void Modosit(Action m) { lock (zar) { m(); Ment(); } Valtozott(); }

        public bool Szunet { get { lock (zar) return a.Szunet; } set { Modosit(() => a.Szunet = value); } }
        public Tetel Most { get { lock (zar) return most; } }
        public List<Tetel> Mind() { lock (zar) return a.Tetelek.ToList(); }
        public bool Van { get { lock (zar) return a.Tetelek.Any(t => t.Hiba == ""); } }
        /// Hozzáadja, ami még nincs a listán; a korábban sikertelen újra sorra kerül. Visszaadja, hány új munka lett.
        public int Hozzaad(IEnumerable<Tetel> uj)
        {
            int n = 0;
            Modosit(() => { foreach (var t in uj) { var r = a.Tetelek.Find(t.Ugyanaz); if (r != null && r.Hiba == "") continue; if (r != null) a.Tetelek.Remove(r); a.Tetelek.Add(t); n++; } });
            return n;
        }
        public Tetel Kovetkezo() { Tetel t = null; Modosit(() => { t = most = a.Tetelek.Find(x => x.Hiba == ""); }); return t; }
        /// hiba == null: kész, lekerül a listáról; "": még folytatni kell; más: a listán marad, a hiba szövegével.
        public void Vege(Tetel t, string hiba) { Modosit(() => { most = null; if (hiba == null) a.Tetelek.Remove(t); else t.Hiba = hiba; }); }
        public void Megvan(Tetel t, string srt) { Modosit(() => t.Srt = srt); }
        public void Mozdit(Tetel t, int irany)
        {
            Modosit(() => { int i = a.Tetelek.IndexOf(t), j = i + irany; if (i < 0 || j < 0 || j >= a.Tetelek.Count) return; a.Tetelek.RemoveAt(i); a.Tetelek.Insert(j, t); });
        }
        public void Ujra(Tetel t) { Modosit(() => t.Hiba = ""); }
        /// Az éppen készülőt nem veszi ki (arra a Leállítás való).
        public bool Torol(Tetel t) { bool jo = false; Modosit(() => { if (t != most) jo = a.Tetelek.Remove(t); }); return jo; }

        static readonly HashSet<string> Kiterjesztesek = new HashSet<string>("mp4 mkv ts m2ts mts avi mov webm m4v mpg mpeg wmv flv vob mp3 m4a aac ac3 eac3 dts wav flac ogg opus wma mka".Split(' '));
        public static bool Media(string f) { return Kiterjesztesek.Contains(Path.GetExtension(f).TrimStart('.').ToLowerInvariant()); }
        static string Kulcs(string s) { return Regex.Replace(s.ToLowerInvariant(), @"\d+", x => x.Value.PadLeft(9, '0')); }   // a 2. rész a 10. elé kerüljön
        /// A mappák (almappákkal együtt) videó- és hangfájljai, névsorban.
        public static List<string> Kibont(IEnumerable<string> utak)
        {
            var ki = new List<string>();
            foreach (var u in utak.OrderBy(Kulcs, StringComparer.Ordinal))
            {
                if (!Directory.Exists(u)) { ki.Add(u); continue; }
                try { ki.AddRange(Directory.GetFiles(u).Where(Media).OrderBy(Kulcs, StringComparer.Ordinal)); } catch (Exception) { }
                try { ki.AddRange(Kibont(Directory.GetDirectories(u).Where(d => (new DirectoryInfo(d).Attributes & (FileAttributes.Hidden | FileAttributes.System)) == 0))); } catch (Exception) { }
            }
            return ki;
        }
    }
}
