from zoneinfo import ZoneInfo
import io, os, re, json, time, gzip, math, random, datetime as dt, requests
from concurrent.futures import ThreadPoolExecutor
from PIL import Image, ImageDraw, ImageOps

KEY = os.environ["TMDB_API_KEY"]
# netwerk-id's (series), filmstudio's, en of de dienst in NL gefilterd moet worden
def S(net=(), comp=(), nl=False, prov=()):
    return {"net": list(net), "comp": list(comp), "nl": nl, "prov": list(prov)}

SERVICES = {
    "netflix":     S([213], ["Netflix"], True, ["Netflix"]),
    "prime":       S([1024], ["Amazon Studios", "Amazon MGM Studios"], True, ["Amazon Prime Video"]),
    "appletv":     S([2552], ["Apple Studios", "Apple Original Films"], True, ["Apple TV+", "Apple TV"]),
    "hbomax":      S([49, 3186, 6783], ["HBO Films", "HBO Documentary Films", "HBO Max"], True, ["HBO Max", "Max"]),
    "skyshowtime": S([5944, 4330, 3353], ["SkyShowtime", "Paramount+", "Peacock"], True, ["SkyShowtime"]),
    "viaplay":     S([1585], ["Viaplay"], True, ["Viaplay"]),
    "videoland":   S([1334], ["Videoland"], True, ["Videoland"]),
    "disneyplus":  S([2739], ["Disney+"],
                     True, ["Disney Plus", "Disney+"]),
    "discoveryplus": S([4353], ["discovery+"], True, ["Discovery+", "Discovery +"]),
    "natgeo":      S([43], ["National Geographic"], True),
    "peacock":     S([3353], ["Peacock"], False, ["Peacock Premium"]),
    "hulu":        S([453], ["Hulu"], False, ["Hulu"]),
    "mgmplus":     S([6219, 922], ["MGM+"], False, ["MGM Plus", "MGM+"]),
    "paramountplus": S([4330], ["Paramount+"], False, ["Paramount Plus", "Paramount+"]),
    "starz":       S([318], ["Starz"], False, ["Starz"]),
    "canalplus":   S([285], ["Canal+"], False, ["Canal+"]),
    "britbox":     S([4025], ["BritBox"], False, ["BritBox"]),
    "mubi":        S([], ["MUBI"], False, ["MUBI", "Mubi"]),
}
W, H, PW, PH, GAP = 1920, 1080, 260, 390, 14
NL = {"watch_region": "NL", "with_watch_monetization_types": "flatrate"}
CACHE = {}

POOL = ThreadPoolExecutor(12)

# aanvullende studio- en aanbiedernamen zoals TMDB ze gebruikt
EXTRA_NAMES = {
    "netflix": (["Netflix Studios", "Netflix Animation"], []),
    "prime": (["Prime Video", "Amazon Prime Video"], []),
    "hbomax": (["HBO", "Max Original Films"], []),
    "appletv": (["Apple TV+"], []),
    "viaplay": (["Viaplay Studios", "Viaplay Group"], []),
    "natgeo": (["National Geographic Documentary Films", "National Geographic Films",
                "National Geographic Studios"], []),
    "hulu": (["Hulu Originals", "Hulu Documentary Films"], []),
    "peacock": (["Peacock Original Films"], ["Peacock Premium Plus"]),
    "mgmplus": (["MGM+ Studios", "EPIX", "EPIX Studios"], []),
    "paramountplus": (["Paramount+ Original Movies"], ["Paramount Plus Premium", "Paramount Plus Essential"]),
    "starz": (["Starz Originals"], []),
    "britbox": (["BritBox Originals"], []),
}
for _name, (_comp, _prov) in EXTRA_NAMES.items():
    SERVICES[_name]["comp"] = list(SERVICES[_name]["comp"]) + _comp
    SERVICES[_name]["prov"] = list(SERVICES[_name]["prov"]) + _prov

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
    k = max(1.0, min(2.0, math.sqrt(45 / max(len(posters), 1))))
    PW, PH = round(globals()["PW"] * k), round(globals()["PH"] * k)
    if k > 1:
        posters = [p.resize((PW, PH), Image.LANCZOS) for p in posters]
    cols, rows = math.ceil(2740 / (PW + GAP)), math.ceil(2424 / (PH + GAP))
    wall = Image.new("RGB", (cols * (PW + GAP), rows * (PH + GAP)), (10, 10, 14))
    # populairste posters in het zichtbare midden/rechts
    cells = [(c, r) for c in range(cols) for r in range(rows)]
    pos = lambda c, r: (c * (PW + GAP), r * (PH + GAP) - (c % 2) * PH // 2)
    cx, cy = wall.width * 0.6, wall.height * 0.42
    cells.sort(key=lambda k: (pos(*k)[0] + PW/2 - cx)**2 + (pos(*k)[1] + PH/2 - cy)**2)
    for cell, poster in zip(cells, posters):   # elke poster hooguit een keer
        wall.paste(poster, pos(*cell))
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
# wisselmoment: 03:30, 11:30 en 19:30 Nederlandse tijd
_NU = dt.datetime.now(ZoneInfo("Europe/Amsterdam")) - dt.timedelta(hours=3, minutes=30)
SLOT = f"{_NU.date()}-{_NU.hour // 8}"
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

MORE = {
"award-oscars": """In the Heat of the Night:1967;Oliver!:1968;Midnight Cowboy:1969;Patton:1970;The French Connection:1971;
The Sting:1973;One Flew Over the Cuckoo's Nest:1975;Rocky:1976;Annie Hall:1977;The Deer Hunter:1978;Kramer vs. Kramer:1979;
Ordinary People:1980;Chariots of Fire:1981;Gandhi:1982;Terms of Endearment:1983;Out of Africa:1985;The Last Emperor:1987;
Driving Miss Daisy:1989;Lawrence of Arabia:1962;The Sound of Music:1965;West Side Story:1961;The Apartment:1960;
Ben-Hur:1959;On the Waterfront:1954;All About Eve:1950;Gone with the Wind:1939""",
"award-emmys": """Six Feet Under:2001;The Wire:2002;ER:1994;NYPD Blue:1993;The Practice:1997;Ally McBeal:1997;Seinfeld:1989;
Cheers:1982;Murphy Brown:1988;Sex and the City:1998;Everybody Loves Raymond:1996;Arrested Development:2003;Will & Grace:1998;
The X-Files:1993;Twin Peaks:1990;Deadwood:2004;Boardwalk Empire:2010;Dexter:2006;House:2004;Damages:2007;Justified:2010;
Ozark:2017;Killing Eve:2018;Barry:2018;Euphoria:2019;Pose:2018;Severance:2022;Andor:2022;Slow Horses:2022;The Last of Us:2023;
The Diplomat:2023;Mare of Easttown:2021;The Night Of:2016;Sherlock:2010;Little Britain:2003;John Adams:2008""",
"award-golden-globes": """The Godfather:1972;Chinatown:1974;Rocky:1976;Kramer vs. Kramer:1979;E.T. the Extra-Terrestrial:1982;
Amadeus:1984;Out of Africa:1985;Platoon:1986;Born on the Fourth of July:1989;Scent of a Woman:1992;Forrest Gump:1994;
Braveheart:1995;Titanic:1997;Saving Private Ryan:1998;Toy Story 2:1999;Almost Famous:2000;Moulin Rouge!:2001;
The Hours:2002;Lost in Translation:2003;Walk the Line:2005;Dreamgirls:2006;Sweeney Todd: The Demon Barber of Fleet Street:2007;
Vicky Cristina Barcelona:2008;The Kids Are All Right:2010;Rocketman:2019""",
"award-bafta": """Lawrence of Arabia:1962;Tom Jones:1963;Dr. Strangelove:1964;My Fair Lady:1964;Midnight Cowboy:1969;
Butch Cassidy and the Sundance Kid:1969;Cabaret:1972;Annie Hall:1977;Manhattan:1979;The Elephant Man:1980;Chariots of Fire:1981;
Gandhi:1982;Educating Rita:1983;The Killing Fields:1984;A Room with a View:1985;Jean de Florette:1986;The Last Emperor:1987;
The Full Monty:1997;Slumdog Millionaire:2008;The Graduate:1967;A Man for All Seasons:1966;The Apartment:1960;Ben-Hur:1959;
The Bridge on the River Kwai:1957;Chinatown:1974;One Flew Over the Cuckoo's Nest:1975""",
"award-cannes": """The Third Man:1949;Marty:1955;The Cranes Are Flying:1957;Black Orpheus:1959;La Dolce Vita:1960;Viridiana:1961;
The Leopard:1963;The Umbrellas of Cherbourg:1964;A Man and a Woman:1966;Blow-Up:1966;If....:1968;MASH:1970;The Go-Between:1971;
The Conversation:1974;Scarecrow:1973;Padre Padrone:1977;All That Jazz:1979;Kagemusha:1980;Missing:1982;The Ballad of Narayama:1983;
The Mission:1986;Pelle the Conqueror:1987;Farewell My Concubine:1993;The Best Intentions:1992;The Child:2005""",
"award-venice": """Rashomon:1950;Forbidden Games:1952;Ordet:1955;Aparajito:1956;The Great War:1959;General della Rovere:1959;
Last Year at Marienbad:1961;Ivan's Childhood:1962;Red Desert:1964;Sandra:1965;The Battle of Algiers:1966;Belle de Jour:1967;
Atlantic City:1980;Gloria:1980;The German Sisters:1981;The State of Things:1982;First Name: Carmen:1983;Vagabond:1985;
The Green Ray:1986;Au revoir les enfants:1987;The Legend of the Holy Drinker:1988;A City of Sadness:1989;
Rosencrantz & Guildenstern Are Dead:1990;Close to Eden:1991;The Story of Qiu Ju:1992;Keep Cool:1997;The Way We Laughed:1998;
The Return:2003;Sacro GRA:2013""",
}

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
POSTER_ID = {}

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
                         votes=votes, anim=16 in genres, doc=99 in genres, genres=genres,
                         lead={g["id"] for g in d.get("genres", [])[:2]},
                         asia=bool(ASIA & set(d.get("origin_country") or [])))
    POSTER_ID.setdefault(INFO[key]["poster"], key)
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

def compose(found, movies=0.75, max_anim=1, max_asia=1, fillers=()):
    """60 unieke posters. Te weinig? Eerst verhouding los, dan passende aanvulling."""
    used = {"anim": 0, "asia": 0}
    limit = {"anim": max_anim, "asia": max_asia}
    chosen, seen, count = [], set(), {"movie": 0, "tv": 0}
    quota = {"movie": round(TOTAL * movies)}
    quota["tv"] = TOTAL - quota["movie"]

    def take(pool, use_quota=False, use_limits=True):
        for i in pool:
            if len(chosen) >= TOTAL:
                return
            flags = [f for f in used if i[f]]
            if i["poster"] in seen or (use_quota and count[i["kind"]] >= quota[i["kind"]]):
                continue
            if use_limits and any(limit[f] is not None and used[f] >= limit[f] for f in flags):
                continue
            for f in flags:
                used[f] += 1
            seen.add(i["poster"])
            count[i["kind"]] += 1
            chosen.append(i)

    take(found, use_quota=True)
    take(found)
    pools = [found]
    for filler in fillers:
        if len(chosen) >= TOTAL:
            break
        pools.append(filler())
        take(pools[-1])
    for pool in pools:   # allerlaatste redmiddel: limieten los, nog steeds zonder dubbele
        take(pool, use_limits=False)
    # films en series gelijkmatig over het beeld verdelen
    m = [i for i in chosen if i["kind"] == "movie"]
    t = [i for i in chosen if i["kind"] == "tv"]
    share, out, n = len(m) / (len(chosen) or 1), [], 0
    while m or t:
        src = m if m and (not t or not out or n / len(out) <= share) else t
        n += src is m
        out.append(src.pop(0))
    return [i["poster"] for i in out]

# ---------- zuivere genres ----------
# per lijst: (genres die er eigenlijk niet bij horen, hoofdgenres)
PURE = {
    "genre-comedy": ({28, 27, 53, 80, 10759, 16, 14, 878, 10765}, {35}),
    "genre-action": ({14, 16, 35, 10751, 10765}, {28, 10759}),
    "genre-thriller": ({35, 16, 10751, 14}, {53}),
    "genre-crime": ({35, 16, 10751, 14, 878, 10765}, {80}),
    "genre-mystery": ({35, 16, 10751}, {9648}),
    "genre-drama": ({28, 12, 14, 878, 27, 16, 35, 10759, 10765}, {18}),
    "genre-romance": ({28, 12, 14, 878, 27, 53, 80, 9648, 16, 10759, 10765}, {10749}),
    "genre-horror": ({35, 16, 10751, 28}, {27}),
    "genre-sci-fi": ({14, 16, 10751, 35}, {878}),
    "genre-fantasy": ({878, 27, 53}, {14}),
    "genre-adventure": ({27, 35}, {12}),
    "genre-war": ({35, 14, 878, 16}, {10752, 10768}),
    "genre-historical": ({14, 878, 35, 16, 27}, {36}),
    "genre-western": ({878, 14, 16}, {37}),
    "genre-family": ({27, 53, 80}, {10751, 10762}),
    "genre-music": ({27, 53, 28}, {10402}),
    "theme-romcom": ({27, 28, 53, 14, 878}, {35, 10749}),
    "theme-christmas": ({27, 53}, set()),
    "theme-holiday": ({27, 53, 80}, set()),
    "theme-summer": ({27, 53}, set()),
    "theme-road-trip": ({27, 878}, set()),
    "theme-spy": ({16, 35, 14}, set()),
    "theme-serial-killer": ({35, 16, 10751}, set()),
    "theme-whodunit": ({16, 14, 27}, set()),
    "theme-legal-drama": ({16, 14, 878, 35}, set()),
    "theme-mafia-gangster": ({16, 14, 10751}, set()),
}
# verwante lijst om mee aan te vullen als een thema te weinig titels heeft
RELATED = {
    "nordic-noir": "genre-crime", "biography": "genre-historical", "sports": "genre-drama",
    "true-story": "genre-biography", "mindfuck": "genre-thriller", "plot-twist": "genre-thriller",
    "serial-killer": "genre-thriller", "spy": "genre-thriller", "whodunit": "genre-mystery",
    "sports-documentary": "genre-documentary", "road-trip": "genre-adventure",
    "nature-wildlife": "genre-documentary", "time-loop": "genre-sci-fi", "legal-drama": "genre-crime",
    "mafia-gangster": "genre-crime", "holiday": "genre-comedy", "summer": "genre-comedy",
    "ai": "genre-sci-fi", "satire-parody": "genre-comedy", "christmas": "genre-family",
    "superhero": "genre-action", "romcom": "genre-romance", "social-issues": "genre-drama",
    "conspiracy": "genre-thriller", "survival": "genre-adventure", "loner": "genre-drama",
}

def purify(found, name):
    """Zuivere titels eerst, hooguit ongeveer 10% mengvormen daartussen."""
    if name not in PURE:
        return found
    wrong, lead = PURE[name]
    out, later = [], []
    for kind, cap, extra in (("movie", 41, 4), ("tv", 14, 1)):
        same = [i for i in found if i["kind"] == kind]
        pure = [i for i in same if not i["genres"] & wrong]
        pure.sort(key=lambda i: bool(lead) and not i["lead"] & lead)
        loose = [i for i in same if i["genres"] & wrong]
        out += pure[:cap] + loose[:extra]
        later += pure[cap:] + loose[extra:]
    later.sort(key=lambda i: bool(i["genres"] & wrong))
    return out + later

# ---------- bronnen ----------
# ---------- dagelijkse wisseling ----------
def words(prefix, text):
    return [prefix + w for w in text.split()]

POOL_150 = set(words("genre-", "comedy action thriller crime mystery drama adventure romance sci-fi "
                     "fantasy horror family animation")
               + words("decade-", "1990s 2000s 2010s 2020s") + words("runtime-", "90-120 120-150")
               + ["netflix", "prime", "disneyplus", "hbomax"])
POOL_100 = set(words("genre-", "war historical western music biography documentary")
               + words("theme-", "true-story serial-killer superhero christmas romcom spy mafia-gangster survival")
               + words("decade-", "1970s 1980s") + ["miniseries", "appletv", "hulu", "paramountplus"])

def pool_size(name):
    return 150 if name in POOL_150 else 100 if name in POOL_100 else 80

def rotate(found, name, movies=0.75):
    """Elke dag een andere selectie uit de bekendste titels; de grootste vaker.
    Onbekende titels komen nooit in de groep en houden hun plek achteraan."""
    low = name in ("genre-nederlands", "genre-nordic-noir")
    minimum = {"movie": 3000, "tv": 1000} if low else {"movie": 40000, "tv": 15000}
    size = pool_size(name)
    share = {"movie": movies, "tv": 1 - movies}
    group, rest = [], []
    for kind in ("movie", "tv"):
        same = [i for i in found if i["kind"] == kind]
        known = [i for i in same if i["votes"] >= minimum[kind] and i["rating"] >= 6]
        known = known[:round(size * share[kind])]
        rng = random.Random(f"{name}{kind}{SLOT}")
        total = len(known)
        keys = {i["id"]: rng.random() ** (1 / (1 - 0.75 * n / total)) for n, i in enumerate(known)}
        group += sorted(known, key=lambda i: -keys[i["id"]])
        ids = {i["id"] for i in known}
        rest += [i for i in same if i["id"] not in ids]
    return group + rest

def shuffled(paths, name):
    """Zelfde posters, elke dag op een andere plek."""
    random.Random(f"{name}{SLOT}").shuffle(paths)
    return paths

def candidates(spec, depth=1):
    items = []
    for kind in ("movie", "tv"):
        if spec[kind] is None:
            continue
        p = params(kind, spec[kind])
        if p is None:
            continue
        items += discover(kind, 4 * depth, sort_by="vote_count.desc", **p)
        items += discover(kind, 2 * depth, sort_by="popularity.desc", **{"vote_count.gte": 5}, **p)
    return items

def ranked(name, depth=1):
    found = famous(infos(candidates(LISTS[name], depth)))
    if name == "theme-true-crime":
        found = [i for i in found if i["doc"]]
    share = 1.0 if name.startswith("runtime-") else 0.0 if name in ("miniseries", "theme-reality-tv") else 0.75
    return purify(rotate(found, name, share), name)

def popular_now():
    return infos(trending() + pages("popular", 10))

def make_list(name):
    found = ranked(name)
    rules, fillers = {}, [lambda: ranked(name, 3)]
    short = name.split("-", 1)[-1]
    related = RELATED.get(short)
    if name.startswith("runtime-"):
        rules["movies"] = 1.0
    if name in ("miniseries", "theme-reality-tv"):
        rules["movies"] = 0.0
    if name == "miniseries":
        found = [i for i in found if i["rating"] >= 7.5] or found
        fillers = [lambda: [i for i in ranked(name, 3) if i["rating"] >= 7]]
    if name == "theme-true-crime":
        crime_docs = F({"with_genres": "99,80"}, {"with_genres": "99,80"}, 10)
        fillers.append(lambda: famous(infos(candidates(crime_docs, 3))))
    if name in ("genre-animation", "genre-family", "theme-christmas"):
        rules["max_anim"] = None
    if name == "theme-korean":
        rules["max_asia"] = None
    if related:
        fillers.append(lambda: ranked(related, 2))
    if not (name.startswith(("decade-", "runtime-")) or name in ("miniseries", "theme-true-crime",
            "theme-reality-tv", "theme-korean", "genre-nederlands")):
        fillers.append(popular_now)
    return compose(found, fillers=fillers, **rules)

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

# ---------- streamingdiensten: alleen originals, vaste verhouding ----------
FILM_SHARE = {"disneyplus": 0.75, "mubi": 0.8}        # overige diensten: 40% films, 60% series
NETWORK_NAMES = {
    "netflix": ["Netflix"], "prime": ["Prime Video", "Amazon Prime Video", "Amazon", "Amazon Freevee", "Freevee"],
    "hbomax": ["HBO", "HBO Max"], "appletv": ["Apple TV", "Apple TV+"], "viaplay": ["Viaplay"],
    "videoland": ["Videoland"], "skyshowtime": ["SkyShowtime", "Paramount+", "Peacock"],
    "disneyplus": ["Disney+"], "discoveryplus": ["Discovery+"],
    "natgeo": ["National Geographic", "Nat Geo", "Nat Geo Wild", "National Geographic Wild"],
    "hulu": ["Hulu"], "peacock": ["Peacock"], "mgmplus": ["MGM+", "EPIX"], "paramountplus": ["Paramount+"],
    "starz": ["Starz"], "canalplus": ["Canal+"], "britbox": ["BritBox"],
}
LISTING = []

def network_ids(name, cfg):
    """Vaste nummers plus netwerken met dezelfde naam uit de dagelijkse TMDB-export."""
    if not LISTING:
        for back in range(5):
            day = TODAY - dt.timedelta(days=back)
            try:
                raw = fetch(f"https://files.tmdb.org/p/exports/tv_network_ids_{day:%m_%d_%Y}.json.gz").content
            except requests.RequestException:
                continue
            LISTING.extend(json.loads(x) for x in gzip.decompress(raw).decode().splitlines() if x)
            break
    ids = list(cfg["net"])
    wanted = {n.lower() for n in NETWORK_NAMES.get(name, [])}
    countries = {"", "US", "NL", "GB"} | ({"FR"} if name == "canalplus" else set()) | (
        {"SE", "NO", "DK", "FI"} if name in ("viaplay", "skyshowtime") else set())
    for n in LISTING:
        if n["name"].lower() in wanted and n["id"] not in ids:
            if get(f"/network/{n['id']}").get("origin_country", "") in countries:
                ids.append(n["id"])
    return ids

def on_service(cfg, kind, pages=5, **extra):
    """Alles wat bij de dienst te streamen is: in NL en in de VS samen."""
    wanted = {n.lower() for n in cfg["prov"]}
    found = []
    for region in (("NL", "US") if cfg["nl"] else ("US",)):
        ids = [str(p["provider_id"]) for p in api(f"/watch/providers/{kind}", watch_region=region)
               if p["provider_name"].lower() in wanted]
        if ids:
            q = {"with_watch_providers": "|".join(ids), "watch_region": region,
                 "with_watch_monetization_types": "flatrate", **extra}
            found += (discover(kind, pages, sort_by="popularity.desc", **q)
                      + discover(kind, pages, sort_by="vote_count.desc", **q))
    return list({i[1]["id"]: i for i in found}.values())

# vanaf dit jaar kan een exclusieve film zonder bioscooprelease als original tellen
SINCE = {"netflix": 2015, "prime": 2015, "hbomax": 2020, "appletv": 2019, "skyshowtime": 2022, "viaplay": 2018,
         "videoland": 2018, "disneyplus": 2019, "discoveryplus": 2021, "hulu": 2017, "peacock": 2020,
         "mgmplus": 2019, "paramountplus": 2021, "starz": 2018, "britbox": 2019}
EXTRAS = re.compile(r"making[ -]of|the making|behind the scenes|featurette|\bspecial\b|concert|\btour\b|reunion|"
                    r"\blive (at|from|in)\b|stand-?up|sneak peek|recap", re.I)

def real_title(item):
    """Geen making-ofs, specials of concertregistraties."""
    x = item[1]
    return not any(EXTRAS.search(str(x.get(k) or "")) for k in ("title", "name", "original_title"))

def is_original(item, cfg, name):
    """Digitale premiere bij de dienst, of alleen daar te zien zonder bioscooprelease."""
    d = get(f"/movie/{item[1]['id']}", append_to_response="release_dates,watch/providers")
    names = [n.lower().replace("+", "") for n in cfg["prov"]]
    premiere = online = False
    for country in d["release_dates"]["results"]:
        for r in country["release_dates"]:
            if r["type"] == 3:
                return False
            if r["type"] in (4, 6):
                online = True
                premiere = premiere or any(n in (r.get("note") or "").lower() for n in names)
    if name == "canalplus":                 # alleen eigen releases
        return premiere
    if name not in SINCE or (d.get("release_date") or "") < str(SINCE[name]):
        return False
    listed = False
    for region in ("US", "NL"):             # de VS is leidend; NL alleen als de dienst het in de VS niet heeft
        offers = d.get("watch/providers", {}).get("results", {}).get(region, {}).get("flatrate", [])
        own = [any(n in p["provider_name"].lower().replace("+", "") for n in names) for p in offers]
        if any(own):
            if not all(own):
                return False
            listed = True
            break
    return premiere or (listed and online)

def original_films(name, cfg):
    today = TODAY.isoformat()
    films = []
    comp = "|".join(map(str, company_ids(cfg["comp"])))
    if comp and name != "canalplus":
        for sort in ("popularity.desc", "vote_count.desc", "vote_average.desc"):
            extra = {"vote_count.gte": 100} if sort == "vote_average.desc" else {}
            films += discover("movie", 5, sort_by=sort, with_companies=comp,
                              **{"primary_release_date.lte": today}, **extra)
    if cfg["prov"]:
        have = {x["id"] for _, x in films}
        since = SINCE.get(name, 2015)
        extra = on_service(cfg, "movie", 12, **{"primary_release_date.gte": f"{since}-01-01",
                                                "primary_release_date.lte": today})
        extra = [i for i in {i[1]["id"]: i for i in extra}.values() if i[1]["id"] not in have and real_title(i)]
        films += [i for i, ok in zip(extra, POOL.map(lambda i: is_original(i, cfg, name), extra)) if ok]
    return films

def current(items, trend):
    """Om en om: nu trending, populair, best beoordeeld. Daarna de rest."""
    items = list({(k, x["id"]): (k, x) for k, x in items if real_title((k, x))}.values())
    hot = sorted((i for i in items if (i[0], i[1]["id"]) in trend), key=lambda i: trend[i[0], i[1]["id"]])
    known = [i for i in items if i[1].get("vote_count", 0) >= 30]
    popular = sorted(known, key=lambda i: -i[1].get("popularity", 0))
    top = sorted((i for i in items if i[1].get("vote_count", 0) >= 200), key=lambda i: -i[1].get("vote_average", 0))
    mixed_order = []
    for n in range(max(len(popular), len(top), len(hot), 0)):
        mixed_order += [l[n] for l in (hot, popular, top) if n < len(l)]
    mixed_order += sorted(items, key=lambda i: -i[1].get("popularity", 0))
    return list({(k, x["id"]): (k, x) for k, x in mixed_order}.values())

TRENDS = {}
def trend_order():
    if not TRENDS:
        for kind in ("movie", "tv"):
            for window in ("day", "week"):
                for page in range(1, 8):
                    for x in api(f"/trending/{kind}/{window}", page=page):
                        TRENDS.setdefault((kind, x["id"]), len(TRENDS))
    return TRENDS

def service(name, cfg):
    today = TODAY.isoformat()
    share = FILM_SHARE.get(name, 0.4)

    def ordered(items):
        return infos(current(items, trend_order())[:150])

    series, films = [], []
    net = "|".join(map(str, network_ids(name, cfg)))
    if net:
        for sort in ("popularity.desc", "vote_count.desc", "vote_average.desc"):
            extra = {"vote_count.gte": 100} if sort == "vote_average.desc" else {}
            series += discover("tv", 5, sort_by=sort, with_networks=net, **{"first_air_date.lte": today}, **extra)
    if name == "mubi":                      # aangekochte titels tellen hier ook mee
        films = original_films(name, {**cfg, "prov": []}) + on_service(cfg, "movie", 8)
        series += on_service(cfg, "tv", 3)
    else:
        films = original_films(name, cfg)
        if name == "skyshowtime":           # zusterdiensten
            for other in ("paramountplus", "peacock"):
                films += original_films(other, SERVICES[other])
    if name == "britbox":                   # BBC-aanbod dat echt op BritBox staat
        bbc = "|".join(map(str, company_ids(["BBC Film", "BBC Studios"])))
        if bbc:
            films += on_service(cfg, "movie", 5, with_companies=bbc)
        series += on_service(cfg, "tv", 5, with_networks="4|9")
    films, series = ordered(films), ordered(series)

    fillers, rules = [], {}
    if name == "disneyplus":                # van de films is hoogstens de helft Walt Disney
        ids = "|".join(map(str, company_ids(["Walt Disney Pictures", "Walt Disney Animation Studios", "Pixar",
                                             "Marvel Studios", "Lucasfilm Ltd."])))
        have = {f["id"] for f in films}
        walt = [i for i in ordered(on_service(cfg, "movie", 6, with_companies=ids)) if i["id"] not in have]
        total = round(TOTAL * share)
        half = min(len(walt), total // 2)
        films = films[:total - half] + walt[:half] + films[total - half:]
        fillers = [lambda: walt[half:]]
        rules = {"max_anim": None}
    print(f"  {name}: {len(films)} films en {len(series)} series beschikbaar", flush=True)
    return compose(films + series, movies=share, fillers=fillers, **rules)

def award(name):
    kinds = ("tv",) if name == "award-emmys" else ("movie",)
    def lookup(text):
        items = [find(e, kinds) for e in text.split(";") if e.strip()]
        return infos([i for i in items if i])
    return shuffled(compose(lookup(AWARDS[name]), movies=0.0 if name == "award-emmys" else 1.0,
                            fillers=[lambda: lookup(MORE[name])]), name)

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
    def wider():
        a = max(TODAY + dt.timedelta(days=1), start) if start > TODAY else start - dt.timedelta(days=60)
        b = end + dt.timedelta(days=365) if start > TODAY else end
        return infos(discover("movie", 10, sort_by="popularity.desc",
                     **{"primary_release_date.gte": a.isoformat(), "primary_release_date.lte": b.isoformat()}))
    return compose(infos(movies + season_between(s, e)), fillers=[wider])

def top_rated():
    items = discover("movie", 15, sort_by="vote_count.desc") + discover("tv", 10, sort_by="vote_count.desc")
    found = [i for i in infos(items + pages("top_rated", 5))
             if i["votes"] >= (500000 if i["kind"] == "movie" else 150000)]
    best = lambda x: sorted(x, key=lambda i: (-i["rating"], -i["votes"]))
    return shuffled(compose(best(found), fillers=[
        lambda: best(i for i in infos(items + pages("top_rated", 10)) if i["votes"] >= 100000)]), "top-rated")

def top10():
    """Nu trending en te streamen bij een van de diensten, gemixt."""
    wanted = {n.lower() for c in SERVICES.values() for n in c["prov"]}
    order = trend_order()
    keys = sorted(order, key=order.get)

    def streaming(key):
        where = get(f"/{key[0]}/{key[1]}/watch/providers")["results"]
        return any(p["provider_name"].lower() in wanted
                   for region in ("NL", "US") for p in where.get(region, {}).get("flatrate", []))

    ok = [k for k, good in zip(keys, POOL.map(streaming, keys)) if good]
    found = [(k, get(f"/{k}/{ident}")) for k, ident in ok[:120]]
    for _, x in found:
        x.setdefault("genre_ids", [g["id"] for g in x.get("genres", [])])
    return compose(infos(found), movies=0.5, fillers=[popular_now])

def interleave(lists):
    return [l[i] for i in range(max(map(len, lists), default=0)) for l in lists if i < len(l)]

def mixed(names):
    return compose(interleave([ranked(n) for n in names]), fillers=[popular_now])

NUVIO = "https://api.nuvio.tv"
NUVIO_KEY = "sb_publishable_1Clq8rlTVACkdcZuqr6_AD__xUUC_EN"    # publieke app-sleutel
PROFILES = (1, 2)

def nuvio(path, body, token=None):
    headers = {"apikey": NUVIO_KEY, **({"Authorization": "Bearer " + token} if token else {})}
    r = requests.post(NUVIO + path, json=body, headers=headers, timeout=60)
    r.raise_for_status()
    return r.json()

def tmdb_id(content_id, kind):
    parts = content_id.split(":")
    if parts[0] == "tmdb" and len(parts) > 1:
        return int(parts[1])
    if parts[0].startswith("tt"):
        hits = get(f"/find/{parts[0]}", external_source="imdb_id")[kind + "_results"]
        return hits[0]["id"] if hits else None

def recommended(profile):
    """Aanbevelingen op basis van wat dit profiel keek (film 85%, serie 2 afleveringen)."""
    token = nuvio("/auth/v1/token?grant_type=password",
                  {"email": os.environ["NUVIO_EMAIL"], "password": os.environ["NUVIO_PASSWORD"]})["access_token"]
    watched = nuvio("/rest/v1/rpc/sync_pull_watched_items",
                    {"p_profile_id": profile, "p_page": 1, "p_page_size": 1000}, token)
    progress = nuvio("/rest/v1/rpc/sync_pull_watch_progress",
                     {"p_profile_id": profile, "p_limit": 500}, token)
    rows = [(r, int(r.get("watched_at") or 0), True) for r in watched]
    rows += [(r, int(r.get("last_watched") or 0),
              int(r.get("position") or 0) >= 0.85 * (int(r.get("duration") or 0) or 10**12)) for r in progress]
    done, last, started = {}, {}, set()
    for r, when, finished in rows:
        cid = str(r.get("content_id") or "")
        kind = {"movie": "movie", "series": "tv", "tv": "tv"}.get(r.get("content_type"))
        if not cid or not kind:
            continue
        started.add((kind, cid))
        if finished:
            done.setdefault((kind, cid), set()).add((r.get("season"), r.get("episode")))
            last[kind, cid] = max(last.get((kind, cid), 0), when)
    seeds = sorted((k for k in done if k[0] == "movie" or len(done[k]) >= 2), key=lambda k: -last[k])
    seen = {(k, tmdb_id(c, k)) for k, c in started}
    score, items = {}, {}
    for n, (kind, cid) in enumerate(seeds[:25]):
        ident = tmdb_id(cid, kind)
        if not ident:
            continue
        for pos, x in enumerate(get(f"/{kind}/{ident}/recommendations")["results"]):
            if (kind, x["id"]) not in seen:
                items[kind, x["id"]] = (kind, x)
                score[kind, x["id"]] = score.get((kind, x["id"]), 0) + 0.93 ** n * (1 - pos / 40)
    best = sorted(items, key=lambda k: -score[k])
    found = [i for i in infos([items[k] for k in best]) if i["rating"] >= 6]
    return compose(shuffled(found[:90], f"recommended-{profile}"), movies=0.5, max_anim=None, max_asia=None,
                   fillers=[popular_now])

def public_lists():
    """Openbare TMDB-lijsten uit lists.txt, aangevuld met populair, trending en best beoordeeld."""
    items = []
    if os.path.exists("lists.txt"):
        for line in open("lists.txt", encoding="utf-8"):
            match = re.search(r"list/(\d+)", line) if not line.startswith("#") else None
            if not match:
                continue
            try:
                data = get(f"/list/{match.group(1)}")
                items += [(x.get("media_type", "movie"), x) for x in data.get("items", [])]
            except requests.HTTPError:
                print("  lijst niet gevonden:", match.group(1))
    for path in ("/trending/movie/week", "/trending/tv/week", "/movie/popular", "/tv/popular",
                 "/movie/top_rated", "/tv/top_rated"):
        kind = "tv" if "tv" in path else "movie"
        items += [(kind, x) for x in api(path)]
    return compose(shuffled(infos(items), "public-lists"), movies=0.5)

WEEKLY = re.compile(r"\bwwe\b|\baew\b|wrestling|smackdown|\bnxt\b|\btna\b|tonight show|late (night|show)", re.I)
SKIP_TV = "10763,10764,10766,10767"      # nieuws, reality, soap, talkshow

def scripted(x):
    """Geen worstel-, talk- of doorlopende wekelijkse shows."""
    genres = {g["id"] for g in x.get("genres", [])} | set(x.get("genre_ids", []))
    if genres & {10763, 10764, 10766, 10767} or WEEKLY.search(f"{x.get('name')} {x.get('original_name')}"):
        return False
    return x.get("number_of_episodes", 0) <= 300 and all(
        y.get("episode_count", 0) <= 30 for y in x.get("seasons", []) if y.get("season_number", 0) > 0)

def upcoming():
    """60% films, 40% series; echt nieuwe titels gaan voor nieuwe seizoenen."""
    start, end = TODAY + dt.timedelta(days=1), TODAY + dt.timedelta(days=180)
    s, e = start.isoformat(), end.isoformat()

    def films(last, pages):
        return discover("movie", pages, sort_by="popularity.desc",
                        **{"primary_release_date.gte": s, "primary_release_date.lte": last})

    def new_series(last, pages):
        found = discover("tv", pages, sort_by="popularity.desc", without_genres=SKIP_TV,
                         **{"first_air_date.gte": s, "first_air_date.lte": last})
        return [i for i in found if scripted(i[1])]

    returning = [i for i in season_between(s, e) if scripted(i[1])
                 and (i[1].get("first_air_date") or "") < s]
    later = (TODAY + dt.timedelta(days=365)).isoformat()
    return compose(infos(films(e, 5) + new_series(e, 5)) + infos(returning), movies=0.6,
                   fillers=[lambda: infos(films(later, 10) + new_series(later, 8))])

SPECIALS = {
    "recommended-p1": lambda: recommended(PROFILES[0]),
    "recommended-p2": lambda: recommended(PROFILES[1]),
    "public-lists": public_lists,
    "special-genre-mix": lambda: mixed(["genre-thriller", "genre-action", "genre-comedy", "theme-true-crime",
                                        "genre-documentary", "genre-mystery", "genre-biography"]),
    "special-nieuw": lambda: period(TODAY - dt.timedelta(days=61), TODAY),
    "special-trending": lambda: compose(infos(trending() + pages("popular", 2)), fillers=[popular_now]),
    "special-populair": lambda: compose(infos(pages("popular", 5)), fillers=[popular_now]),
    "special-top-rated": top_rated,
    "special-top10": top10,
    "special-mix": lambda: mixed(["genre-action", "genre-comedy", "genre-drama", "genre-thriller",
                                  "genre-sci-fi", "genre-family", "genre-horror", "decade-1990s",
                                  "decade-2010s"]),
    "special-upcoming": upcoming,
}

def jobs():
    for name, cfg in SERVICES.items():
        yield name, lambda name=name, cfg=cfg: service(name, cfg)
    for name in LISTS:
        yield name, lambda name=name: make_list(name)
    for name in AWARDS:
        yield name, lambda name=name: award(name)
    yield from SPECIALS.items()

def dutch(path):
    """Poster met Nederlandse titel, als TMDB die heeft."""
    kind, tid = POSTER_ID[path]
    nl = get(f"/{kind}/{tid}/images", include_image_language="nl").get("posters", [])
    if nl:
        return max(nl, key=lambda p: (p.get("vote_average", 0), p.get("vote_count", 0)))["file_path"]
    return get(f"/{kind}/{tid}", language="nl-NL").get("poster_path") or path

DIRECTORS = ["Christopher Nolan", "Quentin Tarantino", "Steven Spielberg", "Martin Scorsese",
             "Paul Thomas Anderson", "David Fincher", "Stanley Kubrick", "Denis Villeneuve",
             "Alfred Hitchcock", "Wes Anderson", "David Attenborough"]
ACTORS = ["Leonardo DiCaprio", "Brad Pitt", "Clint Eastwood", "Tom Cruise", "Adam Sandler",
          "Denzel Washington", "Johnny Depp", "Margot Robbie", "Seth Rogen", "Christian Bale",
          "Morgan Freeman", "Katherine Heigl", "Matt Damon", "Angelina Jolie", "Robert De Niro",
          "Robert Downey Jr.", "Ryan Gosling", "Ryan Reynolds", "Tom Hanks", "Will Ferrell",
          "Jim Carrey", "Will Smith"]
# TMDB company-id's (None = op naam zoeken)
STUDIOS = {"20th Century Fox": 25, "Universal Pictures": 33, "Paramount Pictures": 4, "A24": 41077,
           "Lionsgate": 1632, "New Line Cinema": 12, "Sony Pictures": 34, "Metro-Goldwyn-Mayer": 21,
           "Warner Bros. Pictures": 174, "Canal+": None, "Walt Disney Pictures": 2, "DC Films": 128064,
           "Marvel Studios": 420, "DreamWorks Pictures": 7, "Pixar": 3, "Studio Ghibli": 10342,
           "Blumhouse Productions": 3172}

def picture(path, size="h632"):
    return Image.open(io.BytesIO(fetch(f"https://image.tmdb.org/t/p/{size}{path}").content)).convert("RGBA")

def person(name):
    hits = [p for p in api("/search/person", query=name) if p.get("profile_path")]
    hits.sort(key=lambda p: (p["name"].lower() != name.lower(), -p.get("popularity", 0)))
    return picture(hits[0]["profile_path"])

# eigen huisstijl per studio: (achtergrond boven, achtergrond onder, kleur voor eenkleurig logo)
WHITE, GOLD = (255, 255, 255), (232, 190, 90)
STYLE = {
    "20th Century Fox": ((45, 25, 8), (5, 3, 2), GOLD),
    "Universal Pictures": ((20, 55, 120), (2, 6, 20), WHITE),
    "Paramount Pictures": ((120, 180, 240), (235, 190, 170), None),
    "A24": ((12, 12, 12), (0, 0, 0), WHITE),
    "Lionsgate": ((125, 45, 10), (25, 5, 2), (250, 215, 150)),
    "New Line Cinema": ((20, 20, 26), (0, 0, 0), WHITE),
    "Sony Pictures": ((18, 18, 24), (0, 0, 0), WHITE),
    "Metro-Goldwyn-Mayer": ((35, 22, 5), (0, 0, 0), None),
    "Warner Bros. Pictures": ((25, 80, 170), (4, 20, 60), None),
    "Canal+": ((10, 10, 10), (0, 0, 0), WHITE),
    "Walt Disney Pictures": ((25, 70, 160), (6, 15, 55), WHITE),
    "DC Films": ((0, 120, 240), (0, 60, 150), WHITE),
    "Marvel Studios": ((30, 8, 10), (0, 0, 0), None),
    "DreamWorks Pictures": ((20, 60, 110), (3, 12, 35), WHITE),
    "Pixar": ((45, 110, 185), (15, 45, 95), WHITE),
    "Studio Ghibli": ((70, 165, 215), (30, 110, 170), WHITE),
    "Blumhouse Productions": ((30, 110, 65), (5, 35, 20), WHITE),
}

def brand_logo(logo, fg):
    """Eenkleurig logo in de merkkleur; bij kleurenlogo's alleen zwarte tekst oplichten."""
    px = list(logo.getdata())
    solid = [p[:3] for p in px if p[3] > 128]
    if fg is None or not solid:
        mono = False
    else:
        mean = [sum(c) / len(solid) for c in zip(*solid)]
        spread = sum(sum(abs(p[i] - mean[i]) for i in range(3)) for p in solid) / len(solid)
        mono = spread < 60
    dark = lambda p: max(p[:3]) < 90
    if mono:
        px = [(*fg, p[3]) for p in px]
    elif fg is not None or STYLE_DARK:
        px = [(*(fg or WHITE), p[3]) if dark(p) else p for p in px]
    logo.putdata(px)
    return logo

STYLE_DARK = True

def white_on_black(logo):
    mask = logo.getchannel("A")
    if sum(mask.histogram()[129:]) > 0.6 * logo.width * logo.height:     # logo in een gevuld vlak
        grey = logo.convert("L")
        base = max(range(256), key=grey.histogram().__getitem__)
        mask = grey.point(lambda v: 255 if abs(v - base) > 90 else 0)
    mask = mask.crop(mask.getbbox())
    mask = ImageOps.contain(mask, (420, 240), Image.LANCZOS)
    tile = Image.new("RGBA", (600, 420), (0, 0, 0, 255))
    tile.paste((255, 255, 255, 255), ((600 - mask.width) // 2, (420 - mask.height) // 2), mask)
    return tile

def studio(name):
    # eigen afbeelding in de repo-map "studios" gaat voor, bv. studios/Pixar.jpg
    for ext in ("jpg", "png"):
        if os.path.exists(f"studios/{name}.{ext}"):
            return Image.open(f"studios/{name}.{ext}").convert("RGBA")
    cid = STUDIOS[name]
    if cid is None:
        cid = next(c["id"] for c in api("/search/company", query=name)
                   if c["name"].lower() == name.lower() and c.get("logo_path"))
    logo = picture(get(f"/company/{cid}")["logo_path"], "w500")
    if name == "Canal+":
        return white_on_black(logo)
    top, bottom, fg = STYLE[name]
    if name != "Paramount Pictures":
        logo = brand_logo(logo, fg)
    ramp = Image.linear_gradient("L").resize((600, 420))
    tile = Image.composite(Image.new("RGBA", ramp.size, (*bottom, 255)),
                           Image.new("RGBA", ramp.size, (*top, 255)), ramp)
    logo = ImageOps.contain(logo, (390, 240), Image.LANCZOS)
    tile.alpha_composite(logo, ((600 - logo.width) // 2, (420 - logo.height) // 2))
    return tile

def staggered(pictures, rows, bw, bh, gap):
    """Kolommen die om en om verspringen; elke afbeelding precies een keer."""
    n = len(pictures)
    cols = max(1, n // rows)
    start = 0
    for c in range(cols):
        count = n // cols + (c < n % cols)
        x, x2 = round(c * (bw + gap) / cols), round((c + 1) * (bw + gap) / cols)
        shift = (0.22 if c % 2 else -0.22) * (bh + gap) / count
        edges = [0] + [round(r * (bh + gap) / count + shift) for r in range(1, count)] + [bh + gap]
        for r, pic in enumerate(pictures[start:start + count]):
            yield x, edges[r], (x2 - x - gap, edges[r + 1] - edges[r] - gap), pic
        start += count

def render_tiles(pictures, rows, logos=False):
    """Schuine tegels die het hele beeld vullen, elke afbeelding precies een keer."""
    angle, gap, n = 4, 14, len(pictures)
    a = math.radians(angle)
    bw = math.ceil(W * math.cos(a) + H * math.sin(a))   # groot genoeg: geen lege hoeken
    bh = math.ceil(H * math.cos(a) + W * math.sin(a))
    layer = Image.new("RGB", (bw, bh), (10, 10, 14))
    for x, y, size, pic in staggered(pictures, rows, bw, bh, gap):
        if logos:   # achtergrond doortrekken, logo binnen beeld houden
            # waar komt het midden van de tegel op het scherm na het draaien?
            dx, dy = x + size[0] / 2 - bw / 2, y + size[1] / 2 - bh / 2
            sx = W / 2 + dx * math.cos(a) + dy * math.sin(a)
            sy = H / 2 - dx * math.sin(a) + dy * math.cos(a)
            mx = min(max(sx, 170), W - 170) - sx   # zo ver moet het logo opschuiven
            my = min(max(sy, 100), H - 100) - sy
            shift_x = round(mx * math.cos(a) - my * math.sin(a))
            shift_y = round(mx * math.sin(a) + my * math.cos(a))
            front = pic.resize((round(pic.width * size[1] / pic.height), size[1]), Image.LANCZOS)
            edge = front.crop((0, 0, 8, size[1])).resize(size)   # achtergrondverloop
            fill = edge.copy()
            fill.paste(edge, (0, shift_y))
            if shift_y > 0:
                fill.paste(edge.crop((0, 0, size[0], 1)).resize((size[0], shift_y)), (0, 0))
            elif shift_y < 0:
                fill.paste(edge.crop((0, size[1] - 1, size[0], size[1])).resize((size[0], -shift_y)),
                           (0, size[1] + shift_y))
            x0 = (size[0] - front.width) // 2 + shift_x
            part = front.crop((20, 0, front.width - 20, size[1]))
            fill.paste(part, (x0 + 20, shift_y))
        else:
            fill = ImageOps.fit(pic, size, Image.LANCZOS, centering=(0.5, 0.2))
        layer.paste(fill.convert("RGB"), (x, y))
    layer = layer.rotate(angle, resample=Image.BICUBIC)
    left, up = (bw - W) // 2, (bh - H) // 2
    return layer.crop((left, up, left + W, up + H))

def make_tiles():
    groups = {"directors": (DIRECTORS, person, 2), "actors": (ACTORS, person, 3),
              "studios": (list(STUDIOS), studio, 4)}
    failed = []
    for group, (names, load, rows) in groups.items():
        pictures = []
        for n in names:
            try:
                pictures.append(load(n))
            except Exception as e:
                print("  niet gevonden:", n, type(e).__name__)
        if not pictures:
            failed.append(group)
            continue
        random.Random(f"{group}{SLOT}").shuffle(pictures)   # dagelijks andere plek
        render_tiles(pictures, rows, group == "studios").save(f"backdrops/{group}.jpg", quality=88)
        print(group, len(pictures), flush=True)
    return failed

if __name__ == "__main__":
    os.makedirs("backdrops", exist_ok=True)
    load_imdb()
    failed, images = [], {}
    for name, job in jobs():
        try:
            paths = job()
            if not paths:
                raise RuntimeError("geen titels gevonden")
            if name == "genre-nederlands":
                paths = [dutch(p) for p in paths]
            paths = shuffled(list(dict.fromkeys(paths)), "wand-" + name)   # elk wisselmoment andere plekken
            todo = list(dict.fromkeys(p for p in paths if p not in images))
            images.update(zip(todo, POOL.map(download, todo)))
            render([images[p] for p in paths]).save(f"backdrops/{name}.jpg", quality=85)
            print(name, len(set(paths)), flush=True)
        except Exception as e:
            failed.append(name)
            print(name, "mislukt:", type(e).__name__, flush=True)   # geen URL loggen (bevat de key)
    failed += make_tiles()
    if failed:
        raise SystemExit("Mislukt: " + ", ".join(failed))
