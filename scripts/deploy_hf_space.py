"""Deploy AEGIS to a Hugging Face Docker Space.

    hf auth login                                   # once; you paste a WRITE token yourself
    python scripts/deploy_hf_space.py               # -> https://huggingface.co/spaces/<you>/aegis-grid-rl

What it does:
  1. On first run, generates production secrets (JWT secret, admin /
     researcher / verifier API keys, hidden-evaluation key) into `.env.space`
     next to this repo's README. That file is gitignored and never uploaded.
  2. Creates the Space (Docker SDK) if needed and stores the secrets as Space
     *secrets* (encrypted by Hugging Face, injected as environment variables).
  3. Stages a clean build context (backend + frontend sources, no
     node_modules / databases / caches) with deploy/huggingface/Dockerfile as
     the Space's Dockerfile, and uploads it. Hugging Face then builds and
     starts the container.

Re-running redeploys the current code with the same secrets.
Use --rotate-secrets to generate new keys (existing tokens become invalid).
"""

import argparse
import os
import secrets
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRET_FILE = os.path.join(ROOT, ".env.space")
SECRET_KEYS = ("AEGIS_JWT_SECRET", "AEGIS_API_KEYS", "AEGIS_EVAL_KEY")


def generate_secrets():
    tok = secrets.token_urlsafe
    keys = {"admin": "adm_" + tok(24), "researcher": "res_" + tok(24), "verifier": "ver_" + tok(24)}
    return {
        "AEGIS_JWT_SECRET": tok(48),
        "AEGIS_API_KEYS": ",".join("%s:%s:%s" % (r, r, k) for r, k in keys.items()),
        "AEGIS_EVAL_KEY": tok(32),
    }


def read_env(path):
    out = {}
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip()
    return out


def write_env(path, values, space):
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# Production secrets for the Hugging Face Space %s\n" % space)
        fh.write("# KEEP PRIVATE. Gitignored; also stored as Space secrets.\n")
        fh.write("# Sign in to the web UI with the key after 'admin:admin:'.\n")
        for k in SECRET_KEYS:
            fh.write("%s=%s\n" % (k, values[k]))
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def stage(dst):
    def ignore(_dir, names):
        bad = {"node_modules", "dist", "__pycache__", ".hypothesis", ".pytest_cache"}
        return [n for n in names if n in bad or n.endswith((".db", ".db-shm", ".db-wal", ".tsbuildinfo", ".log"))]
    os.makedirs(os.path.join(dst, "backend"))
    shutil.copytree(os.path.join(ROOT, "backend", "aegis"), os.path.join(dst, "backend", "aegis"), ignore=ignore)
    shutil.copy2(os.path.join(ROOT, "backend", "requirements.txt"), os.path.join(dst, "backend", "requirements.txt"))
    shutil.copytree(os.path.join(ROOT, "frontend"), os.path.join(dst, "frontend"), ignore=ignore)
    shutil.copy2(os.path.join(ROOT, "deploy", "huggingface", "Dockerfile"), os.path.join(dst, "Dockerfile"))
    shutil.copy2(os.path.join(ROOT, "deploy", "huggingface", "SPACE_README.md"), os.path.join(dst, "README.md"))


def app_url(space):
    owner, name = space.split("/")
    sub = "%s-%s" % (owner, name)
    return "https://%s.hf.space" % "".join(c if c.isalnum() else "-" for c in sub.lower())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--space", help="<hf-user>/<space-name> (default: <you>/aegis-grid-rl)")
    ap.add_argument("--private", action="store_true")
    ap.add_argument("--rotate-secrets", action="store_true")
    ap.add_argument("--stage-only", metavar="DIR", help="only write the build context to DIR")
    args = ap.parse_args()

    if args.stage_only:
        stage(args.stage_only)
        print("staged build context in", args.stage_only)
        return

    from huggingface_hub import HfApi
    api = HfApi()
    try:
        who = api.whoami()["name"]
    except Exception:
        sys.exit("Not signed in to Hugging Face. Run `hf auth login` with a WRITE token first.")
    space = args.space or "%s/aegis-grid-rl" % who

    if args.rotate_secrets or not os.path.exists(SECRET_FILE):
        values = generate_secrets()
        write_env(SECRET_FILE, values, space)
        print("generated new secrets ->", SECRET_FILE)
    else:
        values = read_env(SECRET_FILE)
        missing = [k for k in SECRET_KEYS if not values.get(k)]
        if missing:
            sys.exit("%s is missing %s (use --rotate-secrets)" % (SECRET_FILE, ", ".join(missing)))

    api.create_repo(space, repo_type="space", space_sdk="docker", exist_ok=True, private=args.private)
    # create_repo(exist_ok=True) never changes an existing Space's visibility,
    # and accounts can default new repos to private: set it explicitly.
    api.update_repo_settings(space, private=args.private, repo_type="space")
    print("visibility:", "private" if args.private else "public")
    for k in SECRET_KEYS:
        api.add_space_secret(space, k, values[k], description="AEGIS production secret")
    with tempfile.TemporaryDirectory() as tmp:
        stage(tmp)
        api.upload_folder(folder_path=tmp, repo_id=space, repo_type="space",
                          commit_message="Deploy AEGIS",
                          delete_patterns=["backend/**", "frontend/**"])
    print("Space:   https://huggingface.co/spaces/%s" % space)
    print("App URL: %s  (first build takes ~5-10 min)" % app_url(space))


if __name__ == "__main__":
    main()
