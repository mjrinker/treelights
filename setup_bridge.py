#!/usr/bin/env python3
"""One-time setup for the Google Home bridge.

Creates bridge_config.json and prints the values to paste into the Google Home Developer Console.
Run it again with --show to print them again.
"""
import getpass, json, os, secrets, sys

from google_bridge import CONFIG_FILE, hash_password, load_config


def show(cfg):
    base = cfg["base_url"]
    print("\nPaste these into your Cloud-to-cloud integration in the Google Home Developer Console:\n")
    print(f"  Client ID:          {cfg['client_id']}")
    print(f"  Client secret:      {cfg['client_secret']}")
    print(f"  Authorization URL:  {base}/oauth/authorize")
    print(f"  Token URL:          {base}/oauth/token")
    print(f"  Cloud fulfillment:  {base}/fulfillment")
    print(f"\nWhen the Google Home app asks you to sign in, use the password you chose here.")
    print("Keep bridge_config.json private. It holds the client secret.\n")


def main():
    if "--show" in sys.argv:
        cfg = load_config()
        if not cfg:
            sys.exit("No bridge_config.json yet. Run this script without --show.")
        return show(cfg)

    if CONFIG_FILE.exists() and input("bridge_config.json already exists. Replace it? [y/N] ").strip().lower() != "y":
        sys.exit("Left it as it was.")

    project_id = input("Google Home Developer Console project ID: ").strip()
    base_url = input("Public HTTPS address of the bridge (for example https://treelights.tail1234.ts.net): ").strip().rstrip("/")
    if not project_id or not base_url.startswith("https://"):
        sys.exit("The project ID is required, and the address must start with https://")

    while True:
        pw = getpass.getpass("Choose a password for linking (8 or more characters): ")
        if len(pw) < 8:
            print("Too short.")
            continue
        if getpass.getpass("Type it again: ") != pw:
            print("They didn't match.")
            continue
        break

    salt = secrets.token_bytes(16)
    cfg = {
        "project_id": project_id,
        "base_url": base_url,
        "device_name": "Christmas tree",
        "client_id": "tree-" + secrets.token_hex(8),
        "client_secret": secrets.token_urlsafe(32),
        "password_salt": salt.hex(),
        "password_hash": hash_password(pw, salt).hex(),
    }
    fd = os.open(CONFIG_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(cfg, f, indent=1)
    show(cfg)


if __name__ == "__main__":
    main()
