using System;
using System.Collections;
using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Web.Script.Serialization;
using D = System.Collections.Generic.Dictionary<string, object>;

namespace Feliratgyar
{
    public class Hiba : Exception { public Hiba(string m) : base(m) { } }
    /// Most nem megy, de később sikerülhet (pl. nincs olasz VPN): a kérés a sorban marad.
    public class Varakozas : Hiba { public Varakozas(string m) : base(m) { } }
    /// Átmeneti hiba, amely drága munkát ismételne: néhány próba után feladjuk.
    public class Ujra : Varakozas { public Ujra(string m) : base(m) { } }
    public class Leallitva : Exception { }
    public class Megallitva : Hiba { public Megallitva() : base("A leírást a PC-n leállították.") { } }
    /// Szünet: a munka félbemarad, de az addig elkészült rész megvan, később innen folytatódik.
    public class Szunetel : Exception { }

    static class J
    {
        static JavaScriptSerializer S() { return new JavaScriptSerializer { MaxJsonLength = int.MaxValue }; }
        public static object Be(string s) { try { return S().DeserializeObject(s); } catch (Exception) { throw new Hiba("Értelmezhetetlen válasz érkezett."); } }
        public static string Ki(object o) { return S().Serialize(o); }
        public static D Obj(object o) { return o as D ?? new D(); }
        public static object Ert(D d, string k) { object v; return d.TryGetValue(k, out v) ? v : null; }
        public static string Szov(D d, string k) { var v = Ert(d, k); return v == null || v is D || v is object[] ? "" : Convert.ToString(v, CultureInfo.InvariantCulture); }
    }

    public class Beallitas
    {
        public string Tarolo = "erteerte1/felirat-posta", KulcsVedett = "", Whisper = "", Ffmpeg = "", Modell = "medium", Nyelv = "it"; public bool Feltolt; public string Extra = "--standard --vad_filter True --vad_method silero_v4 --beam_size 3";
        public int Percenkent = 2;
        public string Api = "https://api.github.com", Rai = "https://www.raiplay.it", Stvr = "https://www.stvr.sk";

        public static string Mappa { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Feliratgyar"); } }
        static string Fajl { get { return Path.Combine(Mappa, "beallitasok.json"); } }
        public static string Kesz { get { return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.MyDocuments), "Feliratgyar"); } }

        public string Kulcs
        {
            get
            {
                if (KulcsVedett == "") return "";
                try { return Encoding.UTF8.GetString(ProtectedData.Unprotect(Convert.FromBase64String(KulcsVedett), null, DataProtectionScope.CurrentUser)); }
                catch (Exception) { return ""; }
            }
            set { KulcsVedett = string.IsNullOrWhiteSpace(value) ? "" : Convert.ToBase64String(ProtectedData.Protect(Encoding.UTF8.GetBytes(value.Trim()), null, DataProtectionScope.CurrentUser)); }
        }

        public static Beallitas Betolt()
        {
            Beallitas b = null;
            try { b = new JavaScriptSerializer().Deserialize<Beallitas>(File.ReadAllText(Fajl)); } catch (Exception) { }
            b = b ?? new Beallitas();
            if (b.Percenkent < 1) b.Percenkent = 2;
            if (!File.Exists(b.Whisper)) b.Whisper = Keres("faster-whisper-xxl.exe", "whisper-faster.exe");
            if (!File.Exists(b.Ffmpeg)) b.Ffmpeg = Keres("ffmpeg.exe");
            return b;
        }
        public void Ment()
        {
            Directory.CreateDirectory(Mappa);
            var d = new D { { "Tarolo", Tarolo }, { "KulcsVedett", KulcsVedett }, { "Whisper", Whisper }, { "Ffmpeg", Ffmpeg }, { "Modell", Modell }, { "Nyelv", Nyelv }, { "Feltolt", Feltolt }, { "Extra", Extra }, { "Percenkent", Percenkent }, { "Api", Api }, { "Rai", Rai }, { "Stvr", Stvr } };
            File.WriteAllText(Fajl, J.Ki(d));
        }
        /// A Subtitle Edit által letöltött példányt keresi meg.
        static string Keres(params string[] nevek)
        {
            var gyokerek = new List<string> {
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), "Subtitle Edit"),
                Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "Subtitle Edit"),
                AppDomain.CurrentDomain.BaseDirectory };
            foreach (var n in nevek)
                foreach (var g in gyokerek)
                    try { var t = Directory.Exists(g) ? Directory.GetFiles(g, n, SearchOption.AllDirectories).FirstOrDefault() : null; if (t != null) return t; } catch (Exception) { }
            foreach (var n in nevek)
                foreach (var p in (Environment.GetEnvironmentVariable("PATH") ?? "").Split(Path.PathSeparator))
                    try { var t = Path.Combine(p.Trim('"'), n); if (File.Exists(t)) return t; } catch (Exception) { }
            return "";
        }
    }

    static class Net
    {
        public const string UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123.0.0.0 Safari/537.36";
        public static string Szoveg(string url, string hol = "a RaiPlay", string honnan = "")
        {
            try
            {
                var r = (HttpWebRequest)WebRequest.Create(url);
                r.UserAgent = UA; if (honnan != "") r.Referer = honnan; r.Timeout = 30000; r.AutomaticDecompression = DecompressionMethods.GZip | DecompressionMethods.Deflate;
                using (var v = r.GetResponse()) using (var s = new StreamReader(v.GetResponseStream(), Encoding.UTF8)) return s.ReadToEnd();
            }
            catch (WebException x)
            {
                var h = x.Response as HttpWebResponse;
                if (h != null && h.StatusCode == HttpStatusCode.NotFound) throw new Hiba("Ez a műsor már nincs fent (" + hol + ").");
                throw new Varakozas("A PC nem éri el ezt az oldalt: " + hol + (h != null ? " (HTTP " + (int)h.StatusCode + ")." : "."));
            }
            catch (IOException) { throw new Varakozas("Megszakadt a kapcsolat: " + hol + "."); }
        }
    }

    public class GitHub
    {
        readonly Beallitas b; readonly string kulcs; bool privat;
        public GitHub(Beallitas b) { this.b = b; kulcs = b.Kulcs; }

        object Hiv(string mod, string ut, object adat, out int kod)
        {
            var r = (HttpWebRequest)WebRequest.Create(b.Api.TrimEnd('/') + "/repos/" + b.Tarolo.Trim().Trim('/') + ut);
            r.Method = mod; r.UserAgent = "Feliratgyar"; r.Accept = "application/vnd.github+json"; r.Timeout = 30000;
            r.Headers["Authorization"] = "Bearer " + kulcs; r.Headers["X-GitHub-Api-Version"] = "2022-11-28";
            try
            {
                if (adat != null)
                {
                    var t = Encoding.UTF8.GetBytes(J.Ki(adat)); r.ContentType = "application/json"; r.ContentLength = t.Length;
                    using (var s = r.GetRequestStream()) s.Write(t, 0, t.Length);
                }
                using (var v = (HttpWebResponse)r.GetResponse()) using (var s = new StreamReader(v.GetResponseStream(), Encoding.UTF8))
                { kod = (int)v.StatusCode; var x = s.ReadToEnd(); return x == "" ? null : J.Be(x); }
            }
            catch (WebException x)
            {
                var h = x.Response as HttpWebResponse;
                kod = h == null ? 0 : (int)h.StatusCode;
                if (kod == 404 || kod == 409 || kod == 422) return null;
                if (kod == 401) throw new Hiba("A GitHub-kulcs lejárt vagy hibás.");
                if (kod == 403) throw new Hiba("A GitHub-kulcsnak nincs joga a tárolóhoz (Contents: Read and write kell).");
                throw new Varakozas("Nem érem el a GitHubot" + (kod > 0 ? " (HTTP " + kod + ")." : "."));
            }
            catch (IOException) { throw new Varakozas("Megszakadt a kapcsolat a GitHubbal."); }
        }

        public void Ellenoriz()
        {
            if (privat) return;
            if (kulcs == "") throw new Hiba("Még nincs megadva a GitHub-kulcs (Beállítások).");
            int k; var d = Hiv("GET", "", null, out k) as D;
            if (d == null) throw new Hiba("Nem találom a(z) " + b.Tarolo + " tárolót, vagy a kulcs nem ehhez való.");
            if (!(J.Ert(d, "private") is bool) || !(bool)J.Ert(d, "private")) throw new Hiba("A(z) " + b.Tarolo + " tároló nyilvános. Privátnak kell lennie.");
            privat = true;
        }
        public List<string> Lista(string mappa)
        {
            int k; var l = Hiv("GET", "/contents/" + mappa, null, out k) as object[];
            return l == null ? new List<string>() : l.Select(x => J.Szov(J.Obj(x), "name")).Where(x => x != "").ToList();
        }
        public string Olvas(string ut)
        {
            int k; var d = Hiv("GET", "/contents/" + ut, null, out k) as D;
            return d == null ? null : Encoding.UTF8.GetString(Convert.FromBase64String(J.Szov(d, "content").Replace("\n", "")));
        }
        public void Ir(string ut, string szoveg, string uzenet)
        {
            for (int i = 0; i < 4; i++)
            {
                int k; var regi = Hiv("GET", "/contents/" + ut, null, out k) as D;
                var t = new D { { "message", uzenet }, { "content", Convert.ToBase64String(Encoding.UTF8.GetBytes(szoveg)) } };
                if (regi != null) t["sha"] = J.Szov(regi, "sha");
                Hiv("PUT", "/contents/" + ut, t, out k);
                if (k == 200 || k == 201) return;
                if (k == 404) throw new Hiba("A kulccsal nem lehet írni a tárolóba (Contents: Read and write kell).");
                Thread.Sleep(1000 * (i + 1));                       // közben más is írt a tárolóba
            }
            throw new Varakozas("Nem sikerült feltölteni a feliratot a GitHubra.");
        }
        public void Torol(string ut)
        {
            for (int i = 0; i < 4; i++)
            {
                int k; var regi = Hiv("GET", "/contents/" + ut, null, out k) as D;
                if (regi == null) return;
                Hiv("DELETE", "/contents/" + ut, new D { { "message", "Feldolgozva" }, { "sha", J.Szov(regi, "sha") } }, out k);
                if (k == 200 || k == 404) return;
                Thread.Sleep(1000 * (i + 1));
            }
        }
    }

    public class Musor { public string Id, PathId, Cim, Hang, Nyelv = "it", Nevek = "", Honnan = "", Valtozat = ""; public double Hossz; public int Sav; public bool Helyi; }

    public class RaiPlay
    {
        readonly string alap;
        public RaiPlay(Beallitas b) { alap = b.Rai.TrimEnd('/'); }

        /// Ugyanaz az azonosító, amelyet a dobozon futó bővítmény (posta.item_id) is számol.
        public static string Azonosito(string pathId)
        {
            string p = Tisztit(pathId);
            using (var h = SHA1.Create()) return string.Concat(h.ComputeHash(Encoding.UTF8.GetBytes("raiplay:" + p)).Select(x => x.ToString("x2"))).Substring(0, 16);
        }
        static string Tisztit(string p)
        {
            p = Regex.Replace((p ?? "").Trim(), @"[?#].*$", "");
            p = Regex.Replace(p, @"^(?:https?:)?//(?:www\.)?raiplay\.it", "");
            p = Regex.Replace(p, @"^/raiplay/", "/");
            return Regex.Replace(p, @"\.(?:html|json)$", "");
        }

        public Musor Megold(string pathId)
        {
            string p = Tisztit(pathId);
            if (!Regex.IsMatch(p, @"^/video/[^\s:\\]+$")) throw new Hiba("Ez nem egy RaiPlay-videó linkje (…raiplay.it/video/… kell).");
            var d = J.Obj(J.Be(Net.Szoveg(alap + p + ".json")));
            var v = J.Obj(J.Ert(d, "video"));
            string cim = J.Szov(J.Obj(J.Ert(d, "program_info")), "name"), nev = J.Szov(d, "name");
            var m = new Musor { Id = Azonosito(p), PathId = p, Cim = cim == "" || nev.Contains(cim) ? nev : cim + " – " + nev, Hossz = Mp(J.Szov(v, "duration")), Nevek = NevLista(d) };
            string cu = J.Szov(v, "content_url");
            if (cu == "") throw new Hiba("Ehhez a műsorhoz nincs lejátszható videó.");
            if (cu.StartsWith("http://") && cu.Contains("rai.it/")) cu = "https" + cu.Substring(4);
            string x = Net.Szoveg(Regex.Replace(cu, @"&output=\d+", "") + "&output=56");
            var u = Regex.Match(x, @"<url type=""content"">\s*<!\[CDATA\[(.*?)\]\]>", RegexOptions.Singleline);
            string url = u.Success ? u.Groups[1].Value.Trim() : "";
            if (url == "" || url.Contains("video_no_available"))
            {
                bool geo = J.Obj(J.Ert(J.Obj(J.Ert(J.Obj(J.Ert(d, "rights_management")), "rights")), "geoprotection")).Count > 0;
                if (geo) throw new Varakozas("Csak Olaszországból érhető el: kapcsold be a PC-n az olasz VPN-t.");
                throw new Hiba("A RaiPlay most nem adja ki ezt a videót.");
            }
            if (Regex.IsMatch(x, @"<license_url>.*?licen[cs]eUrl", RegexOptions.Singleline)) throw new Hiba("Másolásvédett műsor, a hangja nem érhető el.");
            m.Hang = url.Contains(".m3u8") ? HangSav(url) : url;
            return m;
        }
        const string NemNev = "|il|lo|la|i|gli|le|un|uno|una|in|nel|nella|nei|con|per|da|dal|dalla|di|del|della|a|al|alla|ai|e|ed|ma|se|su|sul|sulla|tra|fra|dopo|prima|durante|ospite|ospiti|questa|questo|quando|come|chi|che|torna|intervista|regia|conduce|puntata|stagione|episodio|v|vo|na|s|so|z|zo|k|ku|u|o|od|pre|po|pri|za|do|hrajú|réžia|scenár|účinkujú|uvádza|moderuje|";
        /// A műsor címe, szereplői és a leírásokban szereplő nevek, vesszővel: a Whisper ezekre figyel, így ritkábban hallja félre őket.
        public static string NevLista(D d)
        {
            var pi = J.Obj(J.Ert(d, "program_info")); var ki = new List<string>();
            ki.Add(J.Szov(pi, "name"));
            ki.AddRange(J.Szov(pi, "actors").Split(','));
            foreach (var t in new[] { J.Szov(d, "episode_title"), J.Szov(d, "description"), J.Szov(pi, "description") }) ki.AddRange(Nevek(t));
            return Osszefuz(ki);
        }
        /// Legalább kéttagú tulajdonnevek egy szövegből (Stefano De Martino, Giovanni di Lorenzo).
        public static IEnumerable<string> Nevek(string t)
        {
            foreach (Match m in Regex.Matches(Regex.Replace(t ?? "", "<[^>]+>", " "), @"(?<![\p{L}'’])\p{Lu}[\p{L}'’]*(?:[ ]+(?:(?:de|di|da|del|della|dello|van|von|el)[ ]+)?\p{Lu}[\p{L}'’]+)+"))
            {
                var sz = m.Value.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries).ToList();
                while (sz.Count > 0 && NemNev.Contains("|" + sz[0].ToLowerInvariant() + "|")) sz.RemoveAt(0);
                if (sz.Count >= 2 && sz.Count <= 5 && !sz.All(x => x.ToUpperInvariant() == x)) yield return string.Join(" ", sz);
            }
        }
        public static string Osszefuz(IEnumerable<string> nevek)
        {
            var ki = new List<string>(); int h = 0;
            foreach (var n in nevek)
            {
                string x = Regex.Replace(Regex.Replace(n ?? "", @"[""\\\r\n\t%<>|]", " "), " +", " ").Trim(' ', '.', ';', '-');
                if (x.Length < 3 || x.Length > 40 || ki.Any(y => y.IndexOf(x, StringComparison.OrdinalIgnoreCase) >= 0)) continue;
                if (h + x.Length > 220) break;                      // a túl hosszú lista már zavarja a felismerést
                ki.Add(x); h += x.Length + 2;
            }
            return string.Join(", ", ki);
        }
        static double Mp(string s) { TimeSpan t; return TimeSpan.TryParse(s, CultureInfo.InvariantCulture, out t) ? t.TotalSeconds : 0; }

        /// Külön hangsáv, ha van (az audiodeszkripciót kihagyva), különben a legkisebb kép+hang változat.
        public static string HangSav(string mester, string nyelv = "it", string hol = "a RaiPlay", string honnan = "")
        {
            string m = Net.Szoveg(mester, hol, honnan), legjobb = null;
            if (m.Contains("#EXT-X-KEY") && m.Contains("SAMPLE-AES")) throw new Hiba("Másolásvédett műsor, a hangja nem érhető el.");
            foreach (var s in m.Split('\n').Where(s => s.StartsWith("#EXT-X-MEDIA:") && s.Contains("TYPE=AUDIO")))
            {
                var u = Regex.Match(s, "URI=\"([^\"]+)\"");
                if (!u.Success) continue;
                bool ita = Regex.IsMatch(s, "LANGUAGE=\"" + nyelv, RegexOptions.IgnoreCase) && !Regex.IsMatch(s, "NAME=\"[^\"]*(?:descri|koment|nevid)", RegexOptions.IgnoreCase);
                if (ita) { legjobb = u.Groups[1].Value; break; }
                if (legjobb == null && s.Contains("DEFAULT=YES")) legjobb = u.Groups[1].Value;
            }
            if (legjobb == null)
            {
                var sorok = m.Split('\n').Select(s => s.Trim()).ToArray(); long min = long.MaxValue;
                for (int i = 0; i + 1 < sorok.Length; i++)
                {
                    var bw = Regex.Match(sorok[i], @"^#EXT-X-STREAM-INF:.*?BANDWIDTH=(\d+)");
                    if (bw.Success && !sorok[i + 1].StartsWith("#") && long.Parse(bw.Groups[1].Value) < min) { min = long.Parse(bw.Groups[1].Value); legjobb = sorok[i + 1]; }
                }
            }
            return legjobb == null ? mester : new Uri(new Uri(mester), legjobb).AbsoluteUri;
        }
    }

    /// STVR (szlovák közmédia, korábban RTVS): az archívum műsorai. A lejátszó adatait ugyanúgy kéri le, mint a Kodi-kiegészítő.
    public class Stvr
    {
        const string Hol = "az STVR", Lejatszo = "b=mozilla&p=win&v=97&f=0&d=1";
        readonly string alap;
        public Stvr(Beallitas b) { alap = b.Stvr.TrimEnd('/'); }
        public static bool Ove(string link) { return Regex.IsMatch(link ?? "", @"^(?:https?://)?(?:www\.)?(?:stvr|rtvs)\.sk/", RegexOptions.IgnoreCase); }
        /// /archive/<műsor>/<adás>, a teljes oldalcímből is; üres, ha nem az.
        public static string Tisztit(string p)
        {
            var m = Regex.Match(p ?? "", @"(?:^|/)archiv(?:e)?(?:/extra)?/(\d+)/(\d+)/?(?:[?#].*)?$");
            return m.Success ? "/archive/" + m.Groups[1].Value + "/" + m.Groups[2].Value : "";
        }
        public static string Azonosito(string p)
        {
            using (var h = SHA1.Create()) return string.Concat(h.ComputeHash(Encoding.UTF8.GetBytes("stvr:" + Tisztit(p))).Select(x => x.ToString("x2"))).Substring(0, 16);
        }
        public Musor Megold(string path, string cim = "")
        {
            string p = Tisztit(path);
            if (p == "") throw new Hiba("Ez nem egy STVR-műsor linkje (…stvr.sk/televizia/archiv/szám/szám kell).");
            string honnan = alap + "/";
            var u = Regex.Match(Net.Szoveg(alap + "/embed" + p, Hol, honnan), @"var\s+url\s*=\s*""([^""]+)""\s*\+\s*ruurl");
            if (!u.Success) throw new Ujra("Az STVR lejátszójának adatai nem olvashatók.");
            var d = J.Obj(J.Be(Net.Szoveg(new Uri(new Uri(honnan), u.Groups[1].Value).AbsoluteUri + Lejatszo, Hol, honnan)));
            var lista = J.Ert(d, "playlist") as object[];
            var k = J.Obj(lista != null && lista.Length > 0 ? lista[0] : J.Ert(d, "clip"));
            string url = "";
            foreach (var f in (J.Ert(k, "sources") as object[] ?? new object[0]).Select(J.Obj))
            {
                string x = J.Szov(f, "src");
                if (x != "" && (url == "" || !url.Contains(".m3u8") && x.Contains(".m3u8"))) url = x;
            }
            if (url == "") throw new Varakozas("Az STVR a PC-nek nem adja ki ezt a videót. Ha csak Szlovákiából nézhető, kapcsold a PC VPN-jét szlovákra.");
            if (cim == "") cim = J.Szov(k, "title");
            if (cim == "") cim = "STVR " + p.Substring(9).Replace('/', '-');
            var nevek = new List<string> { Regex.Replace(cim, @"\s+\d{4}\.\d{2}\.\d{2}$", "") }; nevek.AddRange(RaiPlay.Nevek(J.Szov(k, "description")));
            url = new Uri(new Uri(honnan), url).AbsoluteUri;
            return new Musor { Id = Azonosito(p), PathId = p, Cim = cim, Nyelv = "sk", Honnan = honnan, Hossz = Mp(J.Szov(k, "length")), Nevek = RaiPlay.Osszefuz(nevek),
                Hang = url.Contains(".m3u8") ? RaiPlay.HangSav(url, "s[kl]", Hol, honnan) : url };
        }
        static double Mp(string s) { double x = 0; if (Regex.IsMatch(s, @"^\d+(?::\d+){1,2}$")) foreach (var r in s.Split(':')) x = x * 60 + double.Parse(r); return x; }
    }

    /// ERTFLIX (görög közmédia): a külön felirat nélküli, nem védett műsorok. Az adás címét a doboz küldi, a PC csak a hangot tölti le.
    public class Ertflix
    {
        const string Hol = "az ERTFLIX", Honnan = "https://www.ertflix.gr/", Kezd = "https://ert-ucdn.broadpeak-aas.com/";
        public static bool Jo(string id) { return Regex.IsMatch(id ?? "", @"^ERT_[\w.-]+$"); }
        public static string Azonosito(string id)
        {
            using (var h = SHA1.Create()) return string.Concat(h.ComputeHash(Encoding.UTF8.GetBytes("ertflix:" + id)).Select(x => x.ToString("x2"))).Substring(0, 16);
        }
        public Musor Megold(string id, string url, string cim, string sorozat, string leiras)
        {
            Uri u;
            if (!(url ?? "").StartsWith(Kezd) || !Uri.TryCreate(url, UriKind.Absolute, out u) || !u.AbsolutePath.EndsWith(".m3u8")) throw new Hiba("Az ERTFLIX-műsor címe hiányzik a kérésből.");
            string hang;
            try { hang = RaiPlay.HangSav(u.AbsoluteUri, "[a-z]", Hol, Honnan); }
            catch (Varakozas x) { throw new Varakozas(x.Message + " Ha csak Görögországból érhető el, kapcsold a PC VPN-jét görögre."); }
            if (cim == "") cim = "ERTFLIX " + id;
            if (sorozat != "" && cim.IndexOf(sorozat, StringComparison.OrdinalIgnoreCase) < 0) cim = sorozat + " – " + cim;
            var nevek = new List<string> { sorozat }; nevek.AddRange(RaiPlay.Nevek(leiras));
            return new Musor { Id = Azonosito(id), PathId = id, Cim = cim, Nyelv = "en", Honnan = Honnan, Hang = hang, Nevek = RaiPlay.Osszefuz(nevek) };
        }
    }

    /// A Whisper egy kiírt szakasza. Menet közben lemezre kerül, ezért szünet, kilépés vagy áramszünet után is innen folytatható.
    public class Szakasz
    {
        public double Kezd, Veg; public string Szov;
        static readonly CultureInfo C = CultureInfo.InvariantCulture;
        static double Mp(string h, string m, string s) { return (h == "" ? 0 : int.Parse(h)) * 3600 + int.Parse(m) * 60 + double.Parse(s, C); }
        public static Szakasz Elemez(string s, double tol)
        {
            var t = Regex.Match(s, @"\[(?:(\d+):)?(\d+):(\d+\.\d+) --> (?:(\d+):)?(\d+):(\d+\.\d+)\]\s*(.*)");
            return t.Success ? new Szakasz { Kezd = tol + Mp(t.Groups[1].Value, t.Groups[2].Value, t.Groups[3].Value), Veg = tol + Mp(t.Groups[4].Value, t.Groups[5].Value, t.Groups[6].Value), Szov = t.Groups[7].Value.Replace('\t', ' ').Trim() } : null;
        }
        public string Kiir() { var t = TimeSpan.FromSeconds(Kezd); return string.Format("{0}:{1:00}:{2:00}   {3}", (int)t.TotalHours, t.Minutes, t.Seconds, Szov); }
        string Sor() { return Kezd.ToString("0.000", C) + "\t" + Veg.ToString("0.000", C) + "\t" + Szov + "\n"; }
        public static void Ment(string f, IEnumerable<Szakasz> l) { File.WriteAllText(f, string.Concat(l.Select(x => x.Sor()))); }
        public static void Hozzaad(string f, Szakasz x) { File.AppendAllText(f, x.Sor()); }
        public static List<Szakasz> Olvas(string f)
        {
            var l = new List<Szakasz>(); if (!File.Exists(f)) return l;
            string t = File.ReadAllText(f); int v = t.LastIndexOf('\n'); if (v < 0) return l;      // a félbeszakadt utolsó sor nem számít
            foreach (var s in t.Substring(0, v).Split('\n'))
            {
                var m = s.Split('\t'); double a, b;
                if (m.Length == 3 && double.TryParse(m[0], NumberStyles.Float, C, out a) && double.TryParse(m[1], NumberStyles.Float, C, out b) && b >= a) l.Add(new Szakasz { Kezd = a, Veg = b, Szov = m[2] });
            }
            return l;
        }
        static string Ido(double x) { var t = TimeSpan.FromMilliseconds(Math.Round(x * 1000)); return string.Format("{0:00}:{1:00}:{2:00},{3:000}", (int)t.TotalHours, t.Minutes, t.Seconds, t.Milliseconds); }
        /// A folytatásból készült felirat a műsor eleje óta számolja az időt.
        public static string Tol(string srt, double tol)
        {
            return tol == 0 ? srt : Regex.Replace(srt.TrimStart('\uFEFF'), @"(\d+):(\d\d):(\d\d)[,.](\d{3})(?=\s*-->|\s*$)", m => Ido(tol + Mp(m.Groups[1].Value, m.Groups[2].Value, m.Groups[3].Value + "." + m.Groups[4].Value)), RegexOptions.Multiline);
        }
        const int Sorhossz = 42;
        /// A szünet előtti szakaszok tévéfelirat-méretre tördelve (a Whisper --standard kapcsolója csak a végigfutott leírást tördeli).
        public static string Felirat(IEnumerable<Szakasz> l)
        {
            var ki = new StringBuilder();
            foreach (var x in l)
            {
                var reszek = new List<string>(); string most = "";
                foreach (var szo in x.Szov.Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    if (most != "" && (Ketsor(most + " " + szo) == null || most.Length >= Sorhossz && Regex.IsMatch(most, @"[.!?…]$"))) { reszek.Add(most); most = ""; }
                    most += (most == "" ? "" : " ") + szo;
                }
                if (most != "") reszek.Add(most);
                double ossz = reszek.Sum(r => r.Length), t = x.Kezd;
                foreach (var r in reszek)
                {
                    double v = t + (x.Veg - x.Kezd) * r.Length / ossz;
                    ki.Append("1\n" + Ido(t) + " --> " + Ido(v) + "\n" + (Ketsor(r) ?? r) + "\n\n"); t = v;
                }
            }
            return ki.ToString();
        }
        /// Egy vagy két, nagyjából egyforma sor; null, ha nem fér ki.
        static string Ketsor(string s)
        {
            if (s.Length <= Sorhossz) return s;
            int jo = -1;
            for (int i = s.IndexOf(' '); i > 0; i = s.IndexOf(' ', i + 1)) if (i <= Sorhossz && s.Length - i - 1 <= Sorhossz && (jo < 0 || Math.Abs(s.Length - 2 * i) < Math.Abs(s.Length - 2 * jo))) jo = i;
            return jo < 0 ? null : s.Substring(0, jo) + "\n" + s.Substring(jo + 1);
        }
    }

    public class Motor
    {
        public Beallitas B; public Action<string> Naplo = s => { }; public Action<string> Allapot = s => { };
        public Action<string> Elo = s => { };      // egy elkészült feliratsor; null: új műsor kezdődik
        public Action<int> Halad = n => { };       // 0–100; -1: nincs munka
        volatile bool megall, szunet;
        public Func<bool> Elobb = () => false;     // van-e saját munka, amelyet a dobozok kérései elé kell venni
        /// A folyamatot az esetleges gyermekfolyamataival együtt állítja le.
        static void Ol(Process p)
        {
            try { using (var t = Process.Start(new ProcessStartInfo("taskkill", "/PID " + p.Id + " /T /F") { UseShellExecute = false, CreateNoWindow = true })) t.WaitForExit(5000); } catch (Exception) { }
            try { if (!p.HasExited) p.Kill(); } catch (Exception) { }
        }
        public void Megallit() { lock (zar) if (fut != null) { megall = true; Ol(fut); } }
        public volatile bool Leall;
        /// Szünet: a folyó Whisper leáll, a kész sorok megmaradnak; amíg tart, semmi nem indul el.
        public bool Szunet { get { return szunet; } set { lock (zar) { szunet = value; if (value && fut != null) Ol(fut); } } }
        Process fut; readonly object zar = new object();
        readonly Dictionary<string, DateTime> kesobb = new Dictionary<string, DateTime>(); readonly Dictionary<string, int> hanyszor = new Dictionary<string, int>();
        public Motor(Beallitas b) { B = b; }

        [DllImport("kernel32.dll")] static extern uint SetThreadExecutionState(uint f);
        static void Ebren(bool be) { try { SetThreadExecutionState(be ? 0x80000001u : 0x80000000u); } catch (Exception) { } }

        [StructLayout(LayoutKind.Sequential)] struct Fojtas { public uint Verzio, Maszk, Allapot; }
        [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetProcessInformation(IntPtr p, int osztaly, ref Fojtas f, int meret);
        /// A rejtett ablakú folyamatokat a Windows 11 takarékos módba (lassú magokra) teheti: ezt kikapcsoljuk.
        static void TeljesSebesseg(Process p)
        {
            try { p.PriorityClass = ProcessPriorityClass.Normal; } catch (Exception) { }
            try { var f = new Fojtas { Verzio = 1, Maszk = 1, Allapot = 0 }; SetProcessInformation(p.Handle, 4, ref f, 12); } catch (Exception) { }
        }

        public void Megszakit() { Leall = true; lock (zar) if (fut != null) Ol(fut); }

        /// Egy kör: a tárolóban váró kérések feldolgozása. Visszaadja, hány felirat készült el.
        public int Kor()
        {
            var g = new GitHub(B); g.Ellenoriz();
            int kesz = 0;
            foreach (var f in g.Lista("keresek").Where(x => Regex.IsMatch(x, @"^[0-9a-f]{16}\.json$")))
            {
                if (Leall || szunet || Elobb()) break;
                string id = f.Substring(0, 16); DateTime t;
                if (kesobb.TryGetValue(id, out t) && t > DateTime.UtcNow) continue;
                if (Egy(g, id)) kesz++;
            }
            return kesz;
        }

        bool Egy(GitHub g, string id)
        {
            string ker = g.Olvas("keresek/" + id + ".json");
            if (ker == null) return false;
            var all = g.Olvas("allapot/" + id + ".json");
            if (all != null)
            {
                var a = J.Obj(J.Be(all)); double ido; double.TryParse(J.Szov(a, "ido"), NumberStyles.Any, CultureInfo.InvariantCulture, out ido);
                if (J.Szov(a, "allapot") == "dolgozik" && J.Szov(a, "gep") != Environment.MachineName && Most() - ido < 6 * 3600) return false;   // a másik gép már csinálja
            }
            string cim = id;
            try
            {
                var k = J.Obj(J.Be(ker)); cim = J.Szov(k, "title");
                string forras = J.Szov(k, "source"), ut = J.Szov(k, "path_id");
                if (!(forras == "raiplay" && RaiPlay.Azonosito(ut) == id || forras == "stvr" && Stvr.Tisztit(ut) != "" && Stvr.Azonosito(ut) == id || forras == "ertflix" && Ertflix.Jo(ut) && Ertflix.Azonosito(ut) == id)) throw new Hiba("Ismeretlen kérés.");
                var m = forras == "stvr" ? new Stvr(B).Megold(ut, cim) : forras == "ertflix" ? new Ertflix().Megold(ut, J.Szov(k, "url"), cim, J.Szov(k, "series"), J.Szov(k, "about")) : new RaiPlay(B).Megold(ut);
                string ny = J.Szov(k, "lang"); if (Regex.IsMatch(ny, "^[a-z]{2}$")) m.Nyelv = ny;
                cim = m.Cim; Naplo("Kérés érkezett: " + cim);
                Jelez(g, id, "dolgozik", "");
                string srt = Leir(m);
                try { Naplo("Az eredeti nyelvű felirat másolata: " + Helyben(m, srt)); } catch (Exception x) { Naplo("A helyi másolat nem sikerült: " + x.Message); }
                g.Ir("kesz/" + id + ".srt", srt, "Leirat: " + (cim.Length > 60 ? cim.Substring(0, 60) : cim));
                g.Torol("keresek/" + id + ".json"); g.Torol("allapot/" + id + ".json");
                Naplo("Feltöltve, a doboz pár percen belül letölti és lefordítja: " + cim);
                return true;
            }
            catch (Leallitva) { return false; }
            catch (Szunetel) { try { Jelez(g, id, "var", "A PC-n szüneteltetik a leírást, később folytatja."); } catch (Hiba) { } return false; }
            catch (Exception x)
            {
                bool dragan = x is Ujra || !(x is Hiba); int n = 0;
                if (dragan) { hanyszor.TryGetValue(id, out n); hanyszor[id] = ++n; }
                if ((x is Varakozas || dragan) && n < 5) { kesobb[id] = DateTime.UtcNow.AddMinutes(10); Naplo("Várakozik – " + cim + ": " + x.Message); try { Jelez(g, id, "var", x.Message); } catch (Hiba) { } return false; }
                Naplo("Nem sikerült – " + cim + ": " + x.Message); Jelez(g, id, "hiba", x.Message); g.Torol("keresek/" + id + ".json"); return false;
            }
        }
        static double Most() { return (DateTime.UtcNow - new DateTime(1970, 1, 1)).TotalSeconds; }
        static void Jelez(GitHub g, string id, string a, string u)
        {
            string ut = "allapot/" + id + ".json", regi = a == "var" ? g.Olvas(ut) : null;
            if (regi != null) { var r = J.Obj(J.Be(regi)); if (J.Szov(r, "allapot") == a && J.Szov(r, "uzenet") == u) return; }   // ne írjuk tele a tárolót
            g.Ir(ut, J.Ki(new D { { "allapot", a }, { "uzenet", u }, { "gep", Environment.MachineName }, { "ido", (long)Most() } }), "Állapot");
        }

        /// Próba GitHub nélkül: egy RaiPlay- vagy STVR-link leirata a Dokumentumok\Feliratgyar mappába.
        public string Proba(string link)
        {
            var m = Stvr.Ove(link) ? new Stvr(B).Megold(link) : new RaiPlay(B).Megold(link);
            Naplo("Próba: " + m.Cim);
            string srt = Leir(m);
            string ut = Helyben(m, srt);
            Naplo("Kész: " + ut);
            return ut;
        }
        // a hangsáv kiválasztásához: a fájlokban a nyelv hárombetűs jele szerepel
        static readonly Dictionary<string, string> Harom = new Dictionary<string, string> {
            { "it", "ita" }, { "en", "eng" }, { "fr", "fre|fra" }, { "de", "ger|deu" }, { "es", "spa" }, { "pt", "por" }, { "nl", "dut|nld" }, { "pl", "pol" }, { "cs", "cze|ces" }, { "sk", "slo|slk" },
            { "sl", "slv" }, { "hr", "hrv" }, { "sr", "srp" }, { "ro", "rum|ron" }, { "sv", "swe" }, { "da", "dan" }, { "no", "nor|nob" }, { "fi", "fin" }, { "is", "ice|isl" }, { "ru", "rus" }, { "uk", "ukr" }, { "hu", "hun" } };

        /// Saját videó- vagy hangfájl leirata; nyelv: kétbetűs kód, üres = a Whisper ismeri fel.
        public string Fajl(string ut, string nyelv, string nev = "")
        {
            if (!File.Exists(ut)) throw new Hiba("Nem találom a fájlt: " + ut);
            if (!File.Exists(B.Ffmpeg)) throw new Hiba("Nem találom az ffmpeg.exe-t (Beállítások).");
            var m = new Musor { Cim = nev != "" ? nev : Path.GetFileNameWithoutExtension(ut), Hang = ut, Nyelv = nyelv, Helyi = true };
            var inf = new FileInfo(ut); m.Valtozat = inf.Length + "|" + inf.LastWriteTimeUtc.Ticks;
            using (var h = SHA1.Create()) m.Id = "f" + string.Concat(h.ComputeHash(Encoding.UTF8.GetBytes(ut)).Take(8).Select(x => x.ToString("x2")));
            var savok = new List<string>(); string v; double hossz = 0;
            Futtat(B.Ffmpeg, "-hide_banner -nostdin -i \"" + ut + "\"", sor =>
            {
                var a = Regex.Match(sor, @"Stream #0:\d+(?:\[[^\]]*\])?(?:\((\w+)\))?.*?: Audio:"); if (a.Success) lock (savok) savok.Add(a.Groups[1].Value.ToLowerInvariant() + (Regex.IsMatch(sor, "visual impaired|descri", RegexOptions.IgnoreCase) ? "-ad" : ""));
                var d = Regex.Match(sor, @"Duration: (\d+):(\d+):(\d+)"); if (d.Success) hossz = int.Parse(d.Groups[1].Value) * 3600 + int.Parse(d.Groups[2].Value) * 60 + int.Parse(d.Groups[3].Value);
            }, out v);
            if (savok.Count == 0) throw new Hiba("Ebben a fájlban nincs hang, vagy nem lehet megnyitni.");
            string jel; if (Harom.TryGetValue(nyelv, out jel)) { int i = savok.FindIndex(x => jel.Split('|').Contains(x) || x == nyelv); if (i > 0) { m.Sav = i; Naplo("Több hangsáv van, a(z) " + (i + 1) + ". lesz jó (" + savok[i] + ")."); } }
            m.Hossz = hossz; m.Nevek = RaiPlay.Osszefuz(RaiPlay.Nevek(m.Cim));
            Naplo("Saját fájl: " + m.Cim);
            string ki = Helyben(m, Leir(m));
            Naplo("Kész: " + ki);
            return ki;
        }

        /// A saját fájl eredeti nyelvű felirata a felhőbe: az első doboz, amelyik elindítja a részt, lefordítja, és a magyart is visszateszi.
        public void Feltolt(string srt, string hely, string nyelv, string cim)
        {
            Allapot("Feltöltés a felhőbe: " + hely);
            var g = new GitHub(B); g.Ellenoriz();
            string ut = "eredeti/" + hely + "." + nyelv + ".srt";
            g.Ir(ut, File.ReadAllText(srt, Encoding.UTF8), "Eredeti felirat: " + (cim.Length > 50 ? cim.Substring(0, 50) : cim));
            Naplo("Feltöltve a felhőbe: " + ut);
            try { if (g.Olvas("magyar/sajat/" + hely + ".srt") != null || g.Olvas("magyar/regi/" + hely + ".srt") != null) Naplo("Ehhez már van magyar felirat a felhőben, a dobozok azt töltik be. Új fordítás a dobozon az újrafordítás gombbal kérhető."); }
            catch (Hiba) { }
        }

        /// Másolat a Dokumentumok\Feliratgyar mappába (a Kész feliratok gomb ezt nyitja).
        static string Helyben(Musor m, string srt)
        {
            Directory.CreateDirectory(Beallitas.Kesz);
            string nev = Regex.Replace(m.Cim, "[\\\\/:*?\"<>|]", "."); if (nev.Length > 100) nev = nev.Substring(0, 100);
            string ut = Path.Combine(Beallitas.Kesz, nev.Trim(' ', '.') + (m.Nyelv == "" ? "" : "." + m.Nyelv) + ".srt");
            string t = ut.Substring(0, ut.Length - 4); for (int n = 2; File.Exists(ut); n++) ut = t + " (" + n + ").srt";   // a meglévőt (talán már javítottat) nem írjuk felül
            File.WriteAllText(ut, srt, new UTF8Encoding(true));
            return ut;
        }

        string Leir(Musor m)
        {
            if (!File.Exists(B.Ffmpeg)) throw new Varakozas("Nem találom az ffmpeg.exe-t (a PC-n: Beállítások).");
            if (!File.Exists(B.Whisper)) throw new Varakozas("Nem találom a faster-whisper-xxl.exe-t (a PC-n: Beállítások).");
            string dir = Path.Combine(Beallitas.Mappa, "munka", m.Id), wav = Path.Combine(dir, "hang.wav"), srt, jegy = Path.Combine(dir, "kezdet.txt"), sorok = Path.Combine(dir, "sorok.txt");
            string jel = m.Nyelv + "|" + m.Sav + "|" + m.Valtozat;
            // félbemaradt munka folytatása: a hang és az addig leírt sorok megvannak
            bool folytat = false; try { folytat = File.Exists(wav) && File.ReadAllText(jegy) == jel; } catch (IOException) { }
            if (!folytat) { if (Directory.Exists(dir)) Directory.Delete(dir, true); Directory.CreateDirectory(dir); }
            var regi = folytat ? Szakasz.Olvas(sorok) : new List<Szakasz>(); bool marad = false;
            Ebren(true);
            var ora = Stopwatch.StartNew();
            try
            {
                string lep = m.Helyi ? "Hang kinyerése: " : "Hang letöltése: ";
                Allapot(lep + m.Cim);
                string vege = ""; int k = 0;
                if (!folytat) k = Futtat(B.Ffmpeg, "-hide_banner -nostdin -y -loglevel error -stats" + (m.Helyi ? "" : " -user_agent \"" + Net.UA + "\"" + (m.Honnan == "" ? "" : " -headers \"Referer: " + m.Honnan + "\"")) + " -i \"" + m.Hang.Replace("\"", "%22") + "\" -map 0:a:" + m.Sav + " -vn -ac 1 -ar 16000 -c:a pcm_s16le \"" + wav + "\"",
                    s => { var t = Regex.Match(s, @"time=(\d+:\d+:\d+)"); if (t.Success) { double x = TimeSpan.Parse(t.Groups[1].Value).TotalSeconds; Halad(Szaz(x, m.Hossz)); Allapot(lep + Szazalek(x, m.Hossz) + m.Cim); } }, out vege);
                double mp = File.Exists(wav) ? (new FileInfo(wav).Length - 44) / 32000.0 : 0;
                if (mp < 5 && m.Helyi) throw new Hiba("Nem sikerült kinyerni a hangot. " + vege);
                if (!m.Helyi && (k != 0 || mp < 5)) throw new Ujra("Nem sikerült letölteni a hangot. " + vege);
                if (!m.Helyi && m.Hossz > 60 && mp < m.Hossz * 0.9) throw new Ujra("A hang letöltése félbeszakadt.");
                if (!folytat) File.WriteAllText(jegy, jel);
                double tol = regi.Count > 0 ? Math.Min(regi.Max(x => x.Veg), mp) : 0; string be = wav;
                if (tol > 0 && mp - tol >= 1)
                {
                    be = Path.Combine(dir, "folytatas.wav");
                    k = Futtat(B.Ffmpeg, "-hide_banner -nostdin -y -loglevel error -ss " + tol.ToString("0.000", CultureInfo.InvariantCulture) + " -i \"" + wav + "\" -c:a pcm_s16le \"" + be + "\"", s => { }, out vege);
                    if (k != 0 || !File.Exists(be)) throw new Hiba("Nem sikerült folytatni a leírást. " + vege);
                }
                srt = Path.ChangeExtension(be, ".srt"); if (File.Exists(srt)) File.Delete(srt);
                if (folytat) Naplo(tol > 0 ? "Folytatás " + TimeSpan.FromSeconds((int)tol) + "-tól (" + Szaz(tol, mp) + "% már kész)." : "A hang már megvan, kezdődik a leírás.");
                else Naplo(string.Format((m.Helyi ? "Hang kinyerve" : "Hang letöltve") + " ({0:0} perc műsor, {1:0} mp alatt). Leírás…", mp / 60, ora.Elapsed.TotalSeconds));
                ora.Restart();
                Allapot("Leírás: " + m.Cim);
                string alap = "\"" + be + "\"" + (m.Nyelv == "" ? "" : " --language " + m.Nyelv) + " --model " + B.Modell + " --output_format srt --output_dir \"" + dir + "\"";
                Elo(null); Halad(Szaz(tol, mp));
                foreach (var x in regi) Elo(x.Kiir());
                Action ujra = () => Szakasz.Ment(sorok, regi);          // egy elölről kezdett próbálkozás sorai ne duplázódjanak
                Action<string> hal = s =>
                {
                    var sz = Szakasz.Elemez(s, tol);
                    if (sz == null) return;
                    if (sz.Szov != "") Szakasz.Hozzaad(sorok, sz);
                    Elo(sz.Kiir());
                    Halad(Szaz(sz.Veg, mp)); Allapot("Leírás: " + Szazalek(sz.Veg, mp, ora.Elapsed.TotalSeconds, tol) + m.Cim);
                };
                string nevek = m.Nevek != "" && !B.Extra.Contains("--hotwords") && !B.Extra.Contains("--prefix") ? " --hotwords \"" + m.Nevek + "\"" : "";
                if (nevek != "") Naplo("A Whisper ezekre a nevekre figyel: " + m.Nevek);
                ujra(); k = 0;
                if (tol == 0 || mp - tol >= 1) k = Futtat(B.Whisper, alap + " --beep_off " + B.Extra + nevek, hal, out vege);
                if (!File.Exists(srt) && k != 0 && nevek != "" && ora.Elapsed.TotalSeconds < 60) { Naplo("A nevek megadása ezzel a Whisperrel nem megy, nélküle próbálom."); nevek = ""; ujra(); k = Futtat(B.Whisper, alap + " --beep_off " + B.Extra, hal, out vege); }
                if (!File.Exists(srt) && k == 2) { Naplo("A Whisper nem ismeri az egyik kapcsolót, nélküle próbálom."); ujra(); k = Futtat(B.Whisper, alap, hal, out vege); }
                // a Whisper időnként kilépéskor hibakódot ad, bár a felirat hibátlanul elkészült: a fájl dönt
                if (!File.Exists(srt) && k != 0) throw new Hiba("A Whisper hibával leállt. " + vege);
                string ered = Tisztit(Szakasz.Felirat(regi) + (File.Exists(srt) ? Szakasz.Tol(File.ReadAllText(srt, Encoding.UTF8), tol) : ""), nevek == "" ? "" : m.Nevek);
                if (ered == "") throw new Hiba(File.Exists(srt) ? "A Whisper nem talált beszédet a műsorban." : "A Whisper hibával leállt. " + vege);
                Naplo(string.Format("Leírva {0:0} perc alatt ({2:0.0}-szoros műsoridő), {1} felirat.", ora.Elapsed.TotalMinutes, Regex.Matches(ered, "-->").Count, ora.Elapsed.TotalSeconds / Math.Max(1, mp - tol)));
                return ered;
            }
            catch (Szunetel) { marad = true; Naplo("Szüneteltetve: " + m.Cim); throw; }
            catch (Leallitva) { marad = true; throw; }              // kilépés: a következő indításkor innen folytatódik
            finally { Ebren(false); Halad(-1); Allapot(""); if (!marad) try { Directory.Delete(dir, true); } catch (Exception) { } }
        }
        /// A 30 napnál régebben félbehagyott munkák hangfájljai ne foglalják a helyet.
        public static void Takarit()
        {
            try { foreach (var d in Directory.GetDirectories(Path.Combine(Beallitas.Mappa, "munka"))) if (Directory.GetFiles(d).Select(File.GetLastWriteTimeUtc).DefaultIfEmpty(DateTime.MinValue).Max() < DateTime.UtcNow.AddDays(-30)) Directory.Delete(d, true); } catch (Exception) { }
        }
        static int Szaz(double t, double ossz) { return ossz > 0 ? Math.Min(99, (int)(100 * t / ossz)) : 0; }
        static string Szazalek(double t, double ossz, double eltelt = 0, double tol = 0)
        {
            if (ossz <= 0) return "";
            string h = eltelt > 90 && t - tol > 60 ? ", még kb. " + Math.Max(1, Math.Round(eltelt * (ossz - t) / (t - tol) / 60)) + " perc" : "";
            return Szaz(t, ossz) + "%" + h + " – ";
        }

        // A Whisper kimenete gépenként UTF-8 vagy a Windows kódlapja: bájtonként olvassuk, és soronként döntjük el.
        static readonly Encoding Nyers = Encoding.GetEncoding(28591), Szigoru = new UTF8Encoding(false, true);
        static string Dekodol(string s) { var b = Nyers.GetBytes(s); try { return Szigoru.GetString(b); } catch (ArgumentException) { return Encoding.Default.GetString(b); } }

        int Futtat(string exe, string arg, Action<string> sor, out string vege)
        {
            string utolso = "";
            var i = new ProcessStartInfo(exe, arg) { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true, StandardOutputEncoding = Nyers, StandardErrorEncoding = Nyers, WorkingDirectory = Path.GetDirectoryName(exe) };
            i.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8"; i.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
            DataReceivedEventHandler h = (o, e) => { if (string.IsNullOrWhiteSpace(e.Data)) return; string d = Dekodol(e.Data); if (!d.Contains("time=") && !d.Contains("-->")) utolso = d.Trim(); try { sor(d); } catch (Exception) { } };
            using (var p = new Process { StartInfo = i })
            {
                p.OutputDataReceived += h; p.ErrorDataReceived += h;
                lock (zar) { if (Leall) throw new Leallitva(); if (szunet) throw new Szunetel(); megall = false; p.Start(); fut = p; }
                TeljesSebesseg(p);
                p.BeginOutputReadLine(); p.BeginErrorReadLine(); p.WaitForExit();
                lock (zar) fut = null;
                if (Leall) throw new Leallitva();
                if (szunet && !megall) throw new Szunetel();
                if (megall) { megall = false; throw new Megallitva(); }
                vege = utolso.Length > 160 ? utolso.Substring(0, 160) : utolso;
                return p.ExitCode;
            }
        }

        // A Whisper zenénél, csendnél ezeket a sosem elhangzott sorokat szokta kitalálni.
        static readonly Regex Kitalalt = new Regex(@"amara\.org|qtss|sottotitoli (?:creati|e revisione|a cura)|sous-titrage (?:société radio-canada|st)|untertitel (?:im auftrag|von|der)|subtitles by|titulky (?:vytvo[rř]il|preložil)|subtítulos (?:por|realizados)|^\W*(?:sottotitoli|musica)\W*$", RegexOptions.IgnoreCase);
        static string Csupasz(string s) { return Regex.Replace(s.ToLowerInvariant(), @"[^\p{L}\p{N}]+", " ").Trim(); }
        public static string Tisztit(string srt, string nevek = "")
        {
            var ki = new List<string>(); string elozo = null; int ismet = 0;
            foreach (var blokk in Regex.Split(srt.Replace("\r", "").Trim('\uFEFF', '\n', ' '), @"\n\s*\n"))
            {
                var s = blokk.Split('\n').ToList(); int i = s.FindIndex(x => x.Contains("-->"));
                if (i < 0) continue;
                string szov = string.Join("\n", s.Skip(i + 1).Select(x => x.Trim()).Where(x => x != ""));
                if (szov == "" || Kitalalt.IsMatch(szov)) continue;
                if (nevek != "" && szov.Contains(",") && Csupasz(szov).Contains(" ") && (" " + Csupasz(nevek) + " ").Contains(" " + Csupasz(szov) + " ")) continue;   // csendnél a megadott névsort is „hallhatja”
                ismet = szov == elozo ? ismet + 1 : 0; elozo = szov;
                if (ismet >= 3) continue;                           // beragadt, ismételgetett mondat
                ki.Add(s[i].Trim() + "\n" + szov);
            }
            // A --standard néha az aposztrófnál töri el a szót („perché c” / „'è stata”): visszaillesztjük.
            for (int n = 0; n < ki.Count; n++)
            {
                ki[n] = Regex.Replace(ki[n], @"[ \n](\p{L}+)\n(['’]\p{L})", "\n$1$2");
                var kov = n + 1 < ki.Count ? Regex.Match(ki[n + 1], @"^([^\n]+\n)(['’]\p{L}[\s\S]*)$") : Match.Empty;
                var veg = Regex.Match(ki[n], @"^([^\n]+\n[\s\S]*\S)[ \n]+(\p{L}+)$");
                if (kov.Success && veg.Success) { ki[n] = veg.Groups[1].Value; ki[n + 1] = kov.Groups[1].Value + veg.Groups[2].Value + kov.Groups[2].Value; }
            }
            return string.Concat(ki.Select((x, n) => (n + 1) + "\n" + x + "\n\n"));
        }
    }
}
