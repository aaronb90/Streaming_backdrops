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

# ---------- awards (winnaars volgens Wikidata, geen key nodig) ----------
AWARDS = {
    "award-oscars": "^Academy Award for",
    "award-emmys": "Emmy Award",
    "award-golden-globes": "^Golden Globe",
    "award-bafta": "^BAFTA",
    "award-cannes": "Palme d'Or|Cannes Film Festival",
    "award-venice": "^(Golden Lion|Silver Lion|Volpi Cup)",
}

def award(pattern):
    query = """SELECT DISTINCT ?m ?t ?s WHERE {
      ?a wdt:P31/wdt:P279* wd:Q618779; rdfs:label ?l.
      FILTER(LANG(?l) = "en" && REGEX(?l, "%s"))
      ?i wdt:P166 ?a; wikibase:sitelinks ?s.
      OPTIONAL { ?i wdt:P4947 ?m } OPTIONAL { ?i wdt:P4983 ?t }
      FILTER(BOUND(?m) || BOUND(?t))
    } ORDER BY DESC(?s) LIMIT 90""" % pattern
    rows = fetch("https://query.wikidata.org/sparql",
                 params={"query": query, "format": "json"},
                 headers={"User-Agent": "nuvio-backdrops (GitHub Actions)"}).json()
    items = []
    for row in rows["results"]["bindings"]:
        kind, col = ("movie", "m") if "m" in row else ("tv", "t")
        try:
            items.append((kind, get(f"/{kind}/{row[col]['value']}")))
        except requests.HTTPError:
            pass
    items.sort(key=lambda k: -(k[1].get("vote_average", 0) if k[1].get("vote_count", 0) > 50 else 0))
    return combine([items])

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
    for name, pattern in AWARDS.items():
        yield name, lambda pattern=pattern: award(pattern)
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
