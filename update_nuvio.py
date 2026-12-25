"""Zet ?v=... achter de backdrop-links in Nuvio-collecties, zodat de app de nieuwe afbeelding ophaalt."""
import hashlib, os, re, time, uuid, requests

PROFILES = [1, 2]                     # alleen deze Nuvio-profielen worden aangepast
NUVIO = "https://api.nuvio.tv"
NUVIO_KEY = "sb_publishable_1Clq8rlTVACkdcZuqr6_AD__xUUC_EN"   # publieke app-sleutel

REPO = os.environ.get("GITHUB_REPOSITORY", "")
LINK = re.compile(r"https://raw\.githubusercontent\.com/%s/main/([^?#\s\"]+)(\?v=\w+)?" % re.escape(REPO), re.I)

def call(path, body, token=None):
    headers = {"apikey": NUVIO_KEY}
    if token:
        headers["Authorization"] = "Bearer " + token
    r = requests.post(NUVIO + path, json=body, headers=headers, timeout=30)
    r.raise_for_status()
    return r.json() if r.content else None

def new_url(match):
    """Versie = vingerafdruk van het bestand: de link verandert alleen als het beeld verandert."""
    path = match.group(1)
    if not os.path.isfile(path):
        return match.group(0)
    with open(path, "rb") as f:
        version = hashlib.sha1(f.read()).hexdigest()[:10]
    return match.group(0).split("?")[0] + "?v=" + version

def rewrite(node):
    if isinstance(node, dict):
        return {k: rewrite(v) for k, v in node.items()}
    if isinstance(node, list):
        return [rewrite(v) for v in node]
    if isinstance(node, str):
        return LINK.sub(new_url, node)
    return node

def pull(token, profile):
    rows = call("/rest/v1/rpc/sync_pull_collections", {"p_profile_id": profile}, token)
    return rows[0].get("collections_json") if rows else None

def update(token, profile):
    # tot 3 pogingen: de andere repo kan op hetzelfde moment schrijven
    for attempt in range(3):
        current = pull(token, profile)          # vlak voor het schrijven ophalen
        if not current:
            print(f"profiel {profile}: geen collecties gevonden, niets gedaan")
            return
        changed = rewrite(current)
        if changed == current:
            print(f"profiel {profile}: links zijn actueel")
            return
        call("/rest/v1/rpc/sync_push_collections",
             {"p_profile_id": profile, "p_collections_json": changed,
              "p_origin_client_id": str(uuid.uuid4())}, token)
        print(f"profiel {profile}: links bijgewerkt")
        time.sleep(45)
    if rewrite(pull(token, profile)) != pull(token, profile):
        raise SystemExit(f"profiel {profile}: aanpassing bleef niet staan")

def main():
    if not REPO:
        raise SystemExit("GITHUB_REPOSITORY ontbreekt")
    session = call("/auth/v1/token?grant_type=password",
                   {"email": os.environ["NUVIO_EMAIL"], "password": os.environ["NUVIO_PASSWORD"]})
    for profile in PROFILES:
        update(session["access_token"], profile)

if __name__ == "__main__":
    main()
