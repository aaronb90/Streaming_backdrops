import io, os, time, datetime as dt, requests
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

def pop_and_best(spec, pages=2):
    lists = []
    for kind in ("movie", "tv"):
        if spec[kind] is None:
            continue
        p = params(kind, spec[kind])
        if p is None:
            continue
        lists.append(discover(kind, pages, sort_by="popularity.desc", **{"vote_count.gte": 10}, **p))
        lists.append(discover(kind, pages, sort_by="vote_average.desc",
                              **{"vote_count.gte": spec["votes"]}, **p))
    return lists

def combine(lists):
    found = []
    mix(lists, set(), found)
    return found[:45]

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
    "theme-true-crime": K("true crime"),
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

def award(name):
    kinds = ("tv", "movie") if name == "award-emmys" else ("movie",)
    items = [find(e, kinds) for e in AWARDS[name].split(";") if e.strip()]
    return combine([[i for i in items if i]])

# ---------- speciale lijsten ----------
def simple(path):
    return [[(k, x) for p in (1, 2) for x in api(f"/{k}/{path}", page=p)] for k in ("movie", "tv")]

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

def new_releases():
    start, end = (TODAY - dt.timedelta(days=61)).isoformat(), TODAY.isoformat()
    movies = discover("movie", 3, sort_by="popularity.desc",
                      **{"primary_release_date.gte": start, "primary_release_date.lte": end})
    return combine([movies, season_between(start, end)])

def upcoming():
    start = (TODAY + dt.timedelta(days=1)).isoformat()
    end = (TODAY + dt.timedelta(days=180)).isoformat()
    movies = discover("movie", 3, sort_by="popularity.desc",
                      **{"primary_release_date.gte": start, "primary_release_date.lte": end})
    return combine([movies, season_between(start, end)])

def top10():
    """Benadering: populairste titels per dienst (TMDB heeft geen officiele top 10)."""
    lists = []
    for cfg in SERVICES.values():
        region = "NL" if cfg["nl"] else "US"
        wanted = {n.lower() for n in cfg["prov"]}
        per_kind = []
        for kind in ("movie", "tv"):
            ids = [str(p["provider_id"]) for p in api(f"/watch/providers/{kind}", watch_region=region)
                   if p["provider_name"].lower() in wanted]
            if ids:
                per_kind.append(discover(kind, 1, with_watch_providers="|".join(ids),
                                         watch_region=region, sort_by="popularity.desc")[:5])
        if per_kind:
            lists.append([x for pair in zip(*per_kind) for x in pair])
    return combine(lists)

def genre_mix():
    names = ["genre-thriller", "genre-action", "genre-comedy", "theme-true-crime",
             "genre-documentary", "genre-mystery", "genre-biography"]
    lists = []
    for n in names:
        found = []
        sub = pop_and_best(LISTS[n], 1)
        for i in range(max(map(len, sub), default=0)):
            found += [l[i] for l in sub if i < len(l)]
        lists.append(found)
    return combine(lists)

def general_mix():
    lists = [trending()] + simple("popular") + simple("top_rated")
    for n in ("genre-animation", "genre-horror", "genre-family", "decade-1990s", "theme-korean"):
        lists += pop_and_best(LISTS[n], 1)[:1]
    return combine(lists)

SPECIALS = {
    "special-genre-mix": genre_mix,
    "special-nieuw": new_releases,
    "special-trending": lambda: combine([[x for x in trending() if x[0] == k] for k in ("movie", "tv")]),
    "special-populair": lambda: combine(simple("popular")),
    "special-top-rated": lambda: combine(simple("top_rated")),
    "special-top10": top10,
    "special-mix": general_mix,
    "special-upcoming": upcoming,
}

def jobs():
    for name, cfg in SERVICES.items():
        yield name, lambda cfg=cfg: titles(cfg)
    for name, spec in LISTS.items():
        yield name, lambda spec=spec: combine(pop_and_best(spec))
    for name in AWARDS:
        yield name, lambda name=name: award(name)
    yield from SPECIALS.items()

if __name__ == "__main__":
    os.makedirs("backdrops", exist_ok=True)
    failed, images = [], {}
    with ThreadPoolExecutor(8) as pool:
        for name, job in jobs():
            try:
                paths = job()
                if not paths:
                    raise RuntimeError("geen titels gevonden")
                todo = [p for p in paths if p not in images]
                images.update(zip(todo, pool.map(download, todo)))
                render([images[p] for p in paths]).save(f"backdrops/{name}.jpg", quality=85)
                print(name, len(paths), flush=True)
            except Exception as e:
                failed.append(name)
                print(name, "mislukt:", type(e).__name__, flush=True)   # geen URL loggen (bevat de key)
    if failed:
        raise SystemExit("Mislukt: " + ", ".join(failed))
