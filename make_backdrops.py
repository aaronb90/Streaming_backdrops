import io, os, time, gzip, math, datetime as dt, requests
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw

KEY = os.environ["TMDB_API_KEY"]
# netwerk-id's (series), filmstudio's, en of de dienst in NL gefilterd moet worden
def S(net=(), comp=(), nl=False, prov=()):
    return {"net": list(net), "comp": list(comp), "nl": nl, "prov": list(prov)}

SERVICES = {
    "netflix":     S([213], ["Netflix"], True, ["Netflix"]),
    "prime":       S([1024], ["Amazon Studios", "Amazon MGM Studios"], True, ["Amazon Prime Video"]),
    "appletv":     S([2552], ["Apple Studios", "Apple Original Films"], True, ["Apple TV+", "Apple TV"]),
    "hbomax":      S([49, 3186], [], True, ["HBO Max", "Max"]),
    "skyshowtime": S([5944], [], True, ["SkyShowtime"]),
    "viaplay":     S([1585], [], True, ["Viaplay"]),
    "videoland":   S([1334], [], True, ["Videoland"]),
    "disneyplus":  S([2739], [], True, ["Disney Plus", "Disney+"]),
    "discoveryplus": S([4353], [], True, ["Discovery+", "Discovery +"]),
    "natgeo":      S([43], ["National Geographic"], True),
    "peacock":     S([3353], [], False, ["Peacock Premium"]),
    "hulu":        S([453], [], False, ["Hulu"]),
    "mgmplus":     S([6219, 922], [], False, ["MGM Plus", "MGM+"]),
    "paramountplus": S([4330], [], False, ["Paramount Plus", "Paramount+"]),
    "starz":       S([318], [], False, ["Starz"]),
    "canalplus":   S([285], ["Canal+"], False, ["Canal+"]),
    "britbox":     S([4025], [], False, ["BritBox"]),
    "mubi":        S([], ["MUBI"], False, ["MUBI", "Mubi"]),
}
W, H, PW, PH, GAP = 1920, 1080, 260, 390, 14
NL = {"watch_region": "NL", "with_watch_monetization_types": "flatrate"}
CACHE = {}

POOL = ThreadPoolExecutor(12)

def fetch(url, **kw):
    for attempt in range(4):
        try:
            r = requests.get(url, timeout=90, **kw)
            if r.status_code != 429 and r.status_code < 500:
                break
        except requests.RequestException:
            if attempt == 3:
                raise
        time.sleep(3 * (attempt + 1))
    r.raise_for_status()
    return r

def get(path, **params):
    key = (path, tuple(sorted(params.items())))
    if key not in CACHE:
        CACHE[key] = fetch("https://api.themoviedb.org/3" + path,
                           params={"api_key": KEY, **params}).json()
    return CACHE[key]

def api(path, **params):
    return get(path, **params)["results"]

def company_ids(names):
    return [c["id"] for n in names for c in api("/search/company", query=n)
            if c["name"].lower() == n.lower()]

def trending():
    """Wekelijkse TMDB-trends, een keer opgehaald en gedeeld door alle diensten."""
    if "t" not in CACHE:
        CACHE["t"] = [(k, get(f"/{k}/{x['id']}")) for k in ("tv", "movie")
                      for page in range(1, 6)
                      for x in api(f"/trending/{k}/week", page=page)]
    return CACHE["t"]

def discover(kind, pages=2, **p):
    return [(kind, x) for page in range(1, pages + 1)
            for x in api(f"/discover/{kind}", page=page, **p)]

def mix(lists, seen, found):
    for i in range(max(map(len, lists), default=0)):
        for l in lists:
            if i < len(l):
                kind, x = l[i]
                if x.get("poster_path") and (kind, x["id"]) not in seen:
                    seen.add((kind, x["id"]))
                    found.append(x["poster_path"])

def originals(cfg, comp, nl):
    today = dt.date.today().isoformat()
    queries = []
    if cfg["net"]:
        queries.append(("tv", {"with_networks": "|".join(map(str, cfg["net"])),
                               "first_air_date.lte": today}))
    if comp:
        queries.append(("movie", {"with_companies": "|".join(map(str, comp)),
                                  "primary_release_date.lte": today}))
    popular, best = [], []
    for kind, q in queries:
        q = {**q, **(NL if nl else {})}
        popular += discover(kind, sort_by="popularity.desc", **q)
        best += discover(kind, sort_by="vote_average.desc", **{"vote_count.gte": 100}, **q)
    popular.sort(key=lambda k: -k[1].get("popularity", 0))
    best.sort(key=lambda k: -k[1].get("vote_average", 0))
    hot = [(k, x) for k, x in trending()
           if (k == "tv" and {n["id"] for n in x.get("networks", [])} & set(cfg["net"]))
           or {c["id"] for c in x.get("production_companies", [])} & set(comp)]
    found, seen = [], set()
    mix([hot, popular, best], seen, found)
    return found, seen

def catalogue(cfg, found, seen):
    """Te weinig originals: aanvullen met het aanbod van de dienst."""
    region = "NL" if cfg["nl"] else "US"
    wanted = {n.lower() for n in cfg["prov"]}
    for kind in ("tv", "movie"):
        ids = [str(p["provider_id"]) for p in api(f"/watch/providers/{kind}", watch_region=region)
               if p["provider_name"].lower() in wanted]
        if ids:
            mix([discover(kind, with_watch_providers="|".join(ids), watch_region=region,
                          sort_by="popularity.desc")], seen, found)

def titles(cfg):
    comp = company_ids(cfg["comp"])
    found, seen = originals(cfg, comp, cfg["nl"])
    if cfg["nl"] and len(found) < 20:
        found, seen = originals(cfg, comp, False)
    if len(found) < 15:
        print("  weinig originals:", len(found), "- aangevuld met aanbod")
        catalogue(cfg, found, seen)
    return found[:45]

def download(path):
    r = fetch("https://image.tmdb.org/t/p/w342" + path)
    return Image.open(io.BytesIO(r.content)).convert("RGB").resize((PW, PH), Image.LANCZOS)

def render(posters):
    cols, rows = 10, 6
    wall = Image.new("RGB", (cols * (PW + GAP), rows * (PH + GAP)), (10, 10, 14))
    # populairste posters in het zichtbare midden/rechts
    cells = [(c, r) for c in range(cols) for r in range(rows)]
    pos = lambda c, r: (c * (PW + GAP), r * (PH + GAP) - (c % 2) * PH // 2)
    cx, cy = wall.width * 0.6, wall.height * 0.42
    cells.sort(key=lambda k: (pos(*k)[0] + PW/2 - cx)**2 + (pos(*k)[1] + PH/2 - cy)**2)
    for i, cell in enumerate(cells):
        wall.paste(posters[i % len(posters)], pos(*cell))
    wall = wall.rotate(8, resample=Image.BICUBIC, expand=True)
    x, y = (wall.width - W) // 2, (wall.height - H) // 2
    img = wall.crop((x, y, x + W, y + H))
    # donkerder links en onder, zodat tekst leesbaar blijft
    left = Image.new("L", (W, 1))
    left.putdata([int(235 * max(0, 1 - i / (W * 0.7))) for i in range(W)])
    bottom = Image.new("L", (1, H))
    bottom.putdata([int(230 * max(0, (i / H - 0.5) / 0.5)) for i in range(H)])
    black = Image.new("RGB", (W, H), (8, 8, 12))
    for mask in (left, bottom):
        img.paste(black, (0, 0), mask.resize((W, H)))
    return img

# ---------- extra backdrops: populair + best beoordeeld ----------
TODAY = dt.date.today()
NO_TALK = "10763,10767,10766"   # nieuws, talkshows, soaps

def keyword_ids(names):
    ids = [str(k["id"]) for n in names for k in api("/search/keyword", query=n)
           if k["name"].lower() == n.lower()]
    if not ids:
        print("  geen TMDB-keyword gevonden voor:", ", ".join(names))
    return "|".join(ids)

def F(movie=None, tv=None, votes=100):
    """Filters per soort; None = die soort overslaan. 'kw' = lijst keywords."""
    return {"movie": movie, "tv": tv, "votes": votes}

def G(movie, tv=None, tvkw=()):
    t = {"with_genres": tv} if tv else ({"kw": tvkw} if tvkw else None)
    return F({"with_genres": movie}, t)

def K(*words, movie=None, tv=None):
    return F({"kw": words, **(movie or {})}, {"kw": words, **(tv or {})}, 30)

def params(kind, f):
    p = dict(f)
    if "kw" in p:
        ids = keyword_ids(p.pop("kw"))
        if not ids:
            return None
        p["with_keywords"] = ids
    if kind == "tv" and p.get("with_genres") != "10764":
        p.setdefault("without_genres", NO_TALK)
    return p

def doc(*words):
    f = {"kw": words, "with_genres": "99"}
    return F(f, f, 20)

def years(start, end):
    m, t = {}, {}
    if start:
        m["primary_release_date.gte"] = t["first_air_date.gte"] = f"{start}-01-01"
    m["primary_release_date.lte"] = t["first_air_date.lte"] = min(f"{end}-12-31", TODAY.isoformat())
    return F(m, t)

def minutes(low, high=None):
    m = {"with_runtime.gte": low}
    if high:
        m["with_runtime.lte"] = high
    return F(m, None, 50)

SPORT = ("sports", "sport", "football (soccer)", "boxing")
NORDIC = {"with_origin_country": "SE|NO|DK|IS|FI"}
DUTCH = {"with_original_language": "nl"}
KOREAN = {"with_original_language": "ko"}

LISTS = {
    "genre-comedy": G("35", "35"),
    "genre-action": G("28", "10759"),
    "genre-thriller": G("53", tvkw=("thriller", "psychological thriller")),
    "genre-crime": G("80", "80"),
    "genre-mystery": G("9648", "9648"),
    "genre-nordic-noir": F({**NORDIC, "with_genres": "80|9648|53"},
                           {**NORDIC, "with_genres": "80|9648"}, 30),
    "genre-drama": G("18", "18"),
    "genre-documentary": G("99", "99"),
    "genre-biography": K("biography", "biography film", "biopic", "biographical"),
    "genre-historical": G("36", tvkw=("history", "historical drama", "period drama")),
    "genre-war": G("10752", "10768"),
    "genre-adventure": G("12", tvkw=("adventure",)),
    "genre-sports": K(*SPORT),
    "genre-romance": G("10749", tvkw=("romance",)),
    "genre-sci-fi": F({"with_genres": "878"}, {"with_genres": "10765", "kw": ("science fiction", "space", "dystopia")}),
    "genre-fantasy": F({"with_genres": "14"}, {"with_genres": "10765", "kw": ("fantasy", "magic")}),
    "genre-horror": G("27", tvkw=("horror",)),
    "genre-western": G("37", "37"),
    "genre-family": G("10751", "10751|10762"),
    "genre-animation": G("16", "16"),
    "genre-music": G("10402", tvkw=("music", "musician", "band")),
    "genre-nederlands": F(DUTCH, DUTCH, 15),

    "theme-true-story": K("based on true story"),
    "theme-true-crime": doc("true crime"),
    "theme-mindfuck": K("mindfuck", "mind-bending", "surrealism"),
    "theme-plot-twist": K("plot twist", "twist ending", "surprise ending"),
    "theme-serial-killer": K("serial killer"),
    "theme-spy": K("spy", "espionage"),
    "theme-whodunit": K("whodunit", "murder mystery"),
    "theme-sports-documentary": doc(*SPORT),
    "theme-road-trip": K("road trip"),
    "theme-nature-wildlife": doc("nature", "wildlife", "nature documentary"),
    "theme-time-loop": K("time loop"),
    "theme-legal-drama": K("legal drama", "courtroom", "lawyer"),
    "theme-mafia-gangster": K("mafia", "gangster"),
    "theme-holiday": K("holiday", "vacation"),
    "theme-summer": K("summer", "summer vacation"),
    "theme-ai": K("artificial intelligence (a.i.)", "artificial intelligence"),
    "theme-satire-parody": K("satire", "parody"),
    "theme-christmas": K("christmas"),
    "theme-superhero": K("superhero"),
    "theme-romcom": K("romantic comedy", "romcom"),
    "theme-social-issues": K("social issues", "social commentary"),
    "theme-conspiracy": K("conspiracy"),
    "theme-survival": K("survival"),
    "theme-loner": K("loner"),
    "theme-korean": F(KOREAN, KOREAN, 30),
    "theme-reality-tv": F(None, {"with_genres": "10764"}, 20),

    "runtime-60-min": minutes(30, 60),
    "runtime-60-90": minutes(61, 90),
    "runtime-90-120": minutes(91, 120),
    "runtime-120-150": minutes(121, 150),
    "runtime-150-plus": minutes(151),
    "miniseries": F(None, {"with_type": "2"}),

    **{f"decade-{y}s": years(y, y + 9) for y in range(1960, 2030, 10)},
    "decade-1950s-ouder": years(None, 1959),
}

# ---------- awards: vaste winnaarslijsten (hoofdprijzen), nieuwste eerst ----------
# Formaat "Titel:jaar". Nieuwe winnaar? Zet hem vooraan in de lijst.
OSCARS = """One Battle After Another:2025;Anora:2024;Oppenheimer:2023;Everything Everywhere All at Once:2022;CODA:2021;
Nomadland:2020;Parasite:2019;Green Book:2018;The Shape of Water:2017;Moonlight:2016;Spotlight:2015;Birdman:2014;
12 Years a Slave:2013;Argo:2012;The Artist:2011;The King's Speech:2010;The Hurt Locker:2008;Slumdog Millionaire:2008;
No Country for Old Men:2007;The Departed:2006;Crash:2005;Million Dollar Baby:2004;
The Lord of the Rings: The Return of the King:2003;Chicago:2002;A Beautiful Mind:2001;Gladiator:2000;American Beauty:1999;
Shakespeare in Love:1998;Titanic:1997;The English Patient:1996;Braveheart:1995;Forrest Gump:1994;Schindler's List:1993;
Unforgiven:1992;The Silence of the Lambs:1991;Dances with Wolves:1990;Rain Man:1988;Platoon:1986;Amadeus:1984;
The Godfather Part II:1974;The Godfather:1972;Casablanca:1942"""

EMMYS = """The Pitt:2025;The Studio:2025;Adolescence:2025;Shogun:2024;Hacks:2021;Baby Reindeer:2024;Succession:2018;
The Bear:2022;Beef:2023;Ted Lasso:2020;The White Lotus:2021;The Crown:2016;The Queen's Gambit:2020;Schitt's Creek:2015;
Watchmen:2019;Game of Thrones:2011;Fleabag:2016;Chernobyl:2019;The Marvelous Mrs. Maisel:2017;
The Handmaid's Tale:2017;Veep:2012;Big Little Lies:2017;American Crime Story:2016;Olive Kitteridge:2014;
Breaking Bad:2008;Modern Family:2009;Fargo:2014;Homeland:2011;Behind the Candelabra:2013;Downton Abbey:2010;
Mad Men:2007;30 Rock:2006;Band of Brothers:2001;The Sopranos:1999;The Office:2005;The West Wing:1999;
Friends:1994;Frasier:1993;24:2001;Lost:2004"""

GLOBES = """One Battle After Another:2025;Hamnet:2025;The Brutalist:2024;Emilia Perez:2024;Oppenheimer:2023;Poor Things:2023;
The Fabelmans:2022;The Banshees of Inisherin:2022;The Power of the Dog:2021;West Side Story:2021;Nomadland:2020;
Borat Subsequent Moviefilm:2020;1917:2019;Once Upon a Time in Hollywood:2019;Bohemian Rhapsody:2018;Green Book:2018;
Three Billboards Outside Ebbing, Missouri:2017;Lady Bird:2017;Moonlight:2016;La La Land:2016;The Revenant:2015;
The Martian:2015;Boyhood:2014;The Grand Budapest Hotel:2014;12 Years a Slave:2013;American Hustle:2013;Argo:2012;
Les Miserables:2012;The Descendants:2011;The Artist:2011;The Social Network:2010;Avatar:2009;The Hangover:2009;
Slumdog Millionaire:2008;Atonement:2007;Babel:2006;Brokeback Mountain:2005;The Aviator:2004;Sideways:2004"""

BAFTA = """One Battle After Another:2025;Conclave:2024;Oppenheimer:2023;All Quiet on the Western Front:2022;
The Power of the Dog:2021;Nomadland:2020;1917:2019;Roma:2018;Three Billboards Outside Ebbing, Missouri:2017;
La La Land:2016;The Revenant:2015;Boyhood:2014;12 Years a Slave:2013;Argo:2012;The Artist:2011;
The King's Speech:2010;The Hurt Locker:2008;Slumdog Millionaire:2008;Atonement:2007;The Queen:2006;
Brokeback Mountain:2005;The Aviator:2004;The Lord of the Rings: The Return of the King:2003;The Pianist:2002;
The Lord of the Rings: The Fellowship of the Ring:2001;Gladiator:2000;American Beauty:1999;Shakespeare in Love:1998;
The Full Monty:1997;The English Patient:1996;Sense and Sensibility:1995;Four Weddings and a Funeral:1994;
Schindler's List:1993;Howards End:1992;The Commitments:1991;Goodfellas:1990;Dead Poets Society:1989"""

CANNES = """Fjord:2026;It Was Just an Accident:2025;Anora:2024;Anatomy of a Fall:2023;Triangle of Sadness:2022;Titane:2021;
Parasite:2019;Shoplifters:2018;The Square:2017;I, Daniel Blake:2016;Dheepan:2015;Winter Sleep:2014;
Blue Is the Warmest Color:2013;Amour:2012;The Tree of Life:2011;Uncle Boonmee Who Can Recall His Past Lives:2010;
The White Ribbon:2009;The Class:2008;4 Months, 3 Weeks and 2 Days:2007;The Wind That Shakes the Barley:2006;
L'Enfant:2005;Fahrenheit 9/11:2004;Elephant:2003;The Pianist:2002;The Son's Room:2001;Dancer in the Dark:2000;
Rosetta:1999;Eternity and a Day:1998;Taste of Cherry:1997;Secrets & Lies:1996;Underground:1995;Pulp Fiction:1994;
The Piano:1993;Barton Fink:1991;Wild at Heart:1990;Sex, Lies, and Videotape:1989;Paris, Texas:1984;
Apocalypse Now:1979;Taxi Driver:1976"""

VENICE = """Father Mother Sister Brother:2025;The Room Next Door:2024;Poor Things:2023;All the Beauty and the Bloodshed:2022;
Happening:2021;Nomadland:2020;Joker:2019;Roma:2018;The Shape of Water:2017;The Woman Who Left:2016;From Afar:2015;
A Pigeon Sat on a Branch Reflecting on Existence:2014;Sacro GRA:2013;Pieta:2012;Faust:2011;Somewhere:2010;
Lebanon:2009;The Wrestler:2008;Lust, Caution:2007;Still Life:2006;Brokeback Mountain:2005;Vera Drake:2004;
The Return:2003;The Magdalene Sisters:2002;Monsoon Wedding:2001;The Circle:2000;Not One Less:1999;
Hana-bi:1997;Michael Collins:1996;Cyclo:1995;Vive L'Amour:1994;Before the Rain:1994;Short Cuts:1993;
Three Colors: Blue:1993"""

AWARDS = {"award-oscars": OSCARS, "award-emmys": EMMYS, "award-golden-globes": GLOBES,
          "award-bafta": BAFTA, "award-cannes": CANNES, "award-venice": VENICE}

def find(entry, kinds):
    title, year = entry.strip().rsplit(":", 1)
    for kind in kinds:
        date = "release_date" if kind == "movie" else "first_air_date"
        hits = [x for x in api(f"/search/{kind}", query=title)
                if (x.get(date) or "")[:4].isdigit() and abs(int(x[date][:4]) - int(year)) <= 1]
        if hits:
            exact = [x for x in hits if (x.get("title") or x.get("name", "")).lower() == title.lower()]
            return kind, (exact or hits)[0]
    print("  niet gevonden:", title)

# ---------- IMDb-cijfers (gratis dataset, geen key) ----------
IMDB = {}

def load_imdb():
    try:
        raw = fetch("https://datasets.imdbws.com/title.ratings.tsv.gz").content
        for line in gzip.decompress(raw).decode().splitlines()[1:]:
            tt, rating, votes = line.split("\t")
            if int(votes) >= 500:
                IMDB[tt] = (float(rating), int(votes))
    except Exception as e:
        print("IMDb niet beschikbaar, TMDB-cijfers gebruikt:", type(e).__name__)

# ---------- titelinfo ----------
ASIA = set("JP KR CN HK TW TH IN ID PH VN MY SG PK BD IR IL SA AE KZ LK NP MM KH".split())
INFO = {}

def info(item):
    kind, x = item
    key = (kind, x["id"])
    if key not in INFO:
        try:
            d = get(f"/{kind}/{x['id']}", append_to_response="external_ids")
        except requests.HTTPError:
            return None
        tt = d.get("imdb_id") or (d.get("external_ids") or {}).get("imdb_id")
        if tt in IMDB:
            rating, votes = IMDB[tt]
        else:   # schatting op basis van TMDB (IMDb heeft veel meer stemmen)
            rating, votes = d.get("vote_average", 0), d.get("vote_count", 0) * (20 if IMDB else 40)
        genres = {g["id"] for g in d.get("genres", [])}
        INFO[key] = dict(kind=kind, id=x["id"], poster=d.get("poster_path"), rating=rating,
                         votes=votes, anim=16 in genres, doc=99 in genres,
                         asia=bool(ASIA & set(d.get("origin_country") or [])))
    return INFO[key]

def infos(items):
    """Details ophalen (parallel), zonder dubbele of titels zonder poster."""
    unique = list({(k, x["id"]): (k, x) for k, x in items}.values())
    return [i for i in POOL.map(info, unique) if i and i["poster"]]

def famous(found):
    """Bekendste en best beoordeelde eerst; onbekende titels alleen als er niets anders is."""
    def key(i):
        steps = (50000, 10000, 1000) if i["kind"] == "movie" else (20000, 5000, 500)
        tier = next((n for n, v in enumerate(steps) if i["votes"] >= v), 3)
        if i["rating"] < 6:
            tier += 1
        return tier, -(math.log10(i["votes"] + 1) + 0.6 * (i["rating"] - 6.5))
    return sorted(found, key=key)

# ---------- samenstellen: verhouding en limieten ----------
TOTAL = 60   # aantal vakken in de muur, dus geen herhaling nodig

def compose(found, movies=0.75, max_anim=1, max_asia=1):
    used = {"anim": 0, "asia": 0}
    limit = {"anim": max_anim, "asia": max_asia}
    want = {"movie": round(TOTAL * movies)}
    want["tv"] = TOTAL - want["movie"]
    for k, other in (("movie", "tv"), ("tv", "movie")):
        if not any(i["kind"] == k for i in found):   # soort ontbreekt helemaal
            want[k], want[other] = 0, TOTAL
    chosen, seen = {"movie": [], "tv": []}, set()
    for i in found:
        k = i["kind"]
        flags = [f for f in used if i[f]]
        if i["poster"] in seen or len(chosen[k]) >= want[k]:
            continue
        if any(limit[f] is not None and used[f] >= limit[f] for f in flags):
            continue
        for f in flags:
            used[f] += 1
        seen.add(i["poster"])
        chosen[k].append(i)
    for k in chosen:   # te weinig titels: herhalen, maar nooit de beperkte soorten
        spare = [i for i in chosen[k] if not any(i[f] and limit[f] is not None for f in used)]
        n = 0
        while spare and len(chosen[k]) < want[k]:
            chosen[k].append(spare[n % len(spare)])
            n += 1
    # films en series gelijkmatig verdelen, zodat elk deel van het beeld klopt
    m, t, out = chosen["movie"], chosen["tv"], []
    while m or t:
        share = sum(i["kind"] == "movie" for i in out) / (len(out) or 1)
        src = m if m and (not t or not out or share <= movies) else t
        out.append(src.pop(0))
    return [i["poster"] for i in out]

# ---------- bronnen ----------
def candidates(spec):
    items = []
    for kind in ("movie", "tv"):
        if spec[kind] is None:
            continue
        p = params(kind, spec[kind])
        if p is None:
            continue
        items += discover(kind, 4, sort_by="vote_count.desc", **p)
        items += discover(kind, 2, sort_by="popularity.desc", **{"vote_count.gte": 10}, **p)
    return items

def make_list(name):
    found = famous(infos(candidates(LISTS[name])))
    rules = {}
    if name.startswith("runtime-"):
        rules["movies"] = 1.0
    if name in ("miniseries", "theme-reality-tv"):
        rules["movies"] = 0.0
    if name == "miniseries":
        found = [i for i in found if i["rating"] >= 7.5] or found
    if name == "theme-true-crime":
        found = [i for i in found if i["doc"]]
    if name in ("genre-animation", "genre-family", "theme-christmas"):
        rules["max_anim"] = None
    if name == "theme-korean":
        rules["max_asia"] = None
    return compose(found, **rules)

def blend(a, b):
    """3 bekende, dan 2 actuele (60/40), per soort."""
    out = []
    for kind in ("movie", "tv"):
        x = [i for i in a if i["kind"] == kind]
        y = [i for i in b if i["kind"] == kind and i["id"] not in {j["id"] for j in x[:30]}]
        while x or y:
            out += x[:3] + y[:2]
            x, y = x[3:], y[2:]
    return out

def service(cfg):
    comp = company_ids(cfg["comp"])
    today = TODAY.isoformat()
    own = []
    for nl in ([True, False] if cfg["nl"] else [False]):
        extra = NL if nl else {}
        if cfg["net"]:
            own += discover("tv", 3, sort_by="vote_count.desc",
                            with_networks="|".join(map(str, cfg["net"])),
                            **{"first_air_date.lte": today}, **extra)
        if comp:
            own += discover("movie", 3, sort_by="vote_count.desc",
                            with_companies="|".join(map(str, comp)),
                            **{"primary_release_date.lte": today}, **extra)
        if len(own) >= 40:
            break
    region = "NL" if cfg["nl"] else "US"
    wanted = {n.lower() for n in cfg["prov"]}
    offer_top, offer_hot = [], []
    for kind in ("movie", "tv"):
        ids = [str(p["provider_id"]) for p in api(f"/watch/providers/{kind}", watch_region=region)
               if p["provider_name"].lower() in wanted]
        if ids:
            q = {"with_watch_providers": "|".join(ids), "watch_region": region}
            offer_top += discover(kind, 3, sort_by="vote_count.desc", **q)
            offer_hot += discover(kind, 2, sort_by="popularity.desc", **q)
    own, top = famous(infos(own)), famous(infos(offer_top))
    # originals eerst; aanbod vult aan als er weinig bekende originals zijn
    known = [i for i in own if i["votes"] >= 5000]
    first = known + [i for i in top + own if i not in known]
    hot = infos(offer_hot)
    hot.sort(key=lambda i: i not in own)   # populaire originals voorrang
    return compose(blend(first, hot))

def award(name):
    kinds = ("tv",) if name == "award-emmys" else ("movie",)
    items = [find(e, kinds) for e in AWARDS[name].split(";") if e.strip()]
    return compose(infos([i for i in items if i]), movies=0.0 if name == "award-emmys" else 1.0)

def pages(path, n=3):
    return [(k, x) for p in range(1, n + 1) for k in ("movie", "tv")
            for x in api(f"/{k}/{path}", page=p)]

def season_between(start, end):
    """Series waarvan een (nieuw) seizoen in deze periode start."""
    out = []
    window = {"air_date.gte": start, "air_date.lte": end, "without_genres": NO_TALK}
    for _, x in discover("tv", 4, sort_by="popularity.desc", **window):
        d = get(f"/tv/{x['id']}")
        if any(s["season_number"] > 0 and start <= (s.get("air_date") or "") <= end
               for s in d.get("seasons", [])):
            out.append(("tv", d))
    return out

def period(start, end):
    s, e = start.isoformat(), end.isoformat()
    movies = discover("movie", 4, sort_by="popularity.desc",
                      **{"primary_release_date.gte": s, "primary_release_date.lte": e})
    return compose(infos(movies + season_between(s, e)))

def top_rated():
    items = discover("movie", 15, sort_by="vote_count.desc") + discover("tv", 10, sort_by="vote_count.desc")
    found = [i for i in infos(items + pages("top_rated", 5))
             if i["votes"] >= (500000 if i["kind"] == "movie" else 150000)]
    found.sort(key=lambda i: (-i["rating"], -i["votes"]))
    return compose(found)

def top10():
    """Benadering: populairste titels per dienst (TMDB heeft geen officiele top 10)."""
    per_service = []
    for cfg in SERVICES.values():
        region = "NL" if cfg["nl"] else "US"
        wanted = {n.lower() for n in cfg["prov"]}
        found = []
        for kind in ("movie", "tv"):
            ids = [str(p["provider_id"]) for p in api(f"/watch/providers/{kind}", watch_region=region)
                   if p["provider_name"].lower() in wanted]
            if ids:
                found += discover(kind, 1, with_watch_providers="|".join(ids),
                                  watch_region=region, sort_by="popularity.desc")[:10]
        per_service.append(found)
    return compose(infos(interleave(per_service)))

def interleave(lists):
    return [l[i] for i in range(max(map(len, lists), default=0)) for l in lists if i < len(l)]

def mixed(names):
    return compose(interleave([famous(infos(candidates(LISTS[n]))) for n in names]))

SPECIALS = {
    "special-genre-mix": lambda: mixed(["genre-thriller", "genre-action", "genre-comedy", "theme-true-crime",
                                        "genre-documentary", "genre-mystery", "genre-biography"]),
    "special-nieuw": lambda: period(TODAY - dt.timedelta(days=61), TODAY),
    "special-trending": lambda: compose(infos(trending() + pages("popular", 2))),
    "special-populair": lambda: compose(infos(pages("popular", 5))),
    "special-top-rated": top_rated,
    "special-top10": top10,
    "special-mix": lambda: mixed(["genre-action", "genre-comedy", "genre-drama", "genre-thriller",
                                  "genre-sci-fi", "genre-family", "genre-horror", "decade-1990s",
                                  "decade-2010s"]),
    "special-upcoming": lambda: period(TODAY + dt.timedelta(days=1), TODAY + dt.timedelta(days=180)),
}

def jobs():
    for name, cfg in SERVICES.items():
        yield name, lambda cfg=cfg: service(cfg)
    for name in LISTS:
        yield name, lambda name=name: make_list(name)
    for name in AWARDS:
        yield name, lambda name=name: award(name)
    yield from SPECIALS.items()

if __name__ == "__main__":
    os.makedirs("backdrops", exist_ok=True)
    load_imdb()
    failed, images = [], {}
    for name, job in jobs():
        try:
            paths = job()
            if not paths:
                raise RuntimeError("geen titels gevonden")
            todo = list(dict.fromkeys(p for p in paths if p not in images))
            images.update(zip(todo, POOL.map(download, todo)))
            render([images[p] for p in paths]).save(f"backdrops/{name}.jpg", quality=85)
            print(name, len(set(paths)), flush=True)
        except Exception as e:
            failed.append(name)
            print(name, "mislukt:", type(e).__name__, flush=True)   # geen URL loggen (bevat de key)
    if failed:
        raise SystemExit("Mislukt: " + ", ".join(failed))
