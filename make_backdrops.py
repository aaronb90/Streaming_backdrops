import io, os, datetime as dt, requests
from PIL import Image, ImageDraw

KEY = os.environ["TMDB_API_KEY"]
# network = series van de dienst; companies = eigen filmstudio('s), leeg = alleen series
SERVICES = {
    "netflix":    {"network": 213,  "companies": ["Netflix"]},
    "prime":      {"network": 1024, "companies": ["Amazon Studios", "Amazon MGM Studios"]},
    "disneyplus": {"network": 2739, "companies": []},
    "appletv":    {"network": 2552, "companies": ["Apple Studios", "Apple Original Films"]},
    "hbomax":     {"network": "49|3186", "companies": []},
}
W, H, PW, PH, GAP = 1920, 1080, 260, 390, 14

def api(path, **params):
    r = requests.get("https://api.themoviedb.org/3" + path,
                     params={"api_key": KEY, **params}, timeout=30)
    r.raise_for_status()
    return r.json()["results"]

def company_ids(names):
    ids = []
    for n in names:
        ids += [str(c["id"]) for c in api("/search/company", query=n)
                if c["name"].lower() == n.lower()]
    return "|".join(ids)

def titles(cfg):
    """Populair onder recente releases eerst, daarna aangevuld met alle populaire."""
    today = dt.date.today()
    since = (today - dt.timedelta(days=270)).isoformat()
    queries = [("tv", {"with_networks": cfg["network"]}, "first_air_date")]
    companies = company_ids(cfg["companies"])
    if companies:
        queries.append(("movie", {"with_companies": companies}, "primary_release_date"))
    found, seen = [], set()
    for recent in (True, False):
        lists = []
        for kind, flt, date in queries:
            p = {**flt, "sort_by": "popularity.desc", date + ".lte": today.isoformat()}
            if recent:
                # air_date: ook oudere series met een nieuw seizoen
                p["air_date.gte" if kind == "tv" else date + ".gte"] = since
            lists.append([(kind, x) for page in (1, 2)
                          for x in api(f"/discover/{kind}", page=page, **p)])
        for i in range(max(map(len, lists))):      # series en films om en om
            for l in lists:
                if i < len(l):
                    kind, x = l[i]
                    if x.get("poster_path") and (kind, x["id"]) not in seen:
                        seen.add((kind, x["id"]))
                        found.append(x["poster_path"])
    return found[:45]

def download(path):
    r = requests.get("https://image.tmdb.org/t/p/w342" + path, timeout=30)
    r.raise_for_status()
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

if __name__ == "__main__":
    os.makedirs("backdrops", exist_ok=True)
    failed = []
    for name, cfg in SERVICES.items():
        try:
            posters = [download(p) for p in titles(cfg)]
            if not posters:
                raise RuntimeError("geen titels gevonden")
            render(posters).save(f"backdrops/{name}.jpg", quality=88)
            print(name, len(posters))
        except Exception as e:
            failed.append(name)
            print(name, "mislukt:", type(e).__name__)   # geen URL loggen (bevat de key)
    if failed:
        raise SystemExit("Mislukt: " + ", ".join(failed))
