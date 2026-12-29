"""Keep the published game data on AWS (the site urc-data in the private repo builds-infra).

    python3 scripts/app_data.py list      # which photos are there already, into data/published-headshots.json
    python3 scripts/app_data.py publish   # new photos, then the player list; run after scripts/export_app_data.py

Runs in the data job on GitHub, which signs in to AWS without a stored key. Stdlib only, plus the `aws` command.
AWS_PUBLISH_ROLE and AWS_DATA_BUCKET say where to.
"""
import json
import os
import subprocess
import sys
import tempfile
import urllib.request

from export_app_data import OUT, PUBLISHED

PHOTOS = "headshots/"


def signed_in(folder):
    """The environment for `aws`: GitHub's proof of which repository and branch this is, which AWS takes as the sign-in.
    The proof lasts a few minutes, so every command gets a new one."""
    request = urllib.request.Request(
        os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"] + "&audience=sts.amazonaws.com",
        headers={"Authorization": "Bearer " + os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"]},
    )
    with urllib.request.urlopen(request, timeout=30) as r:
        proof = json.load(r)["value"]
    path = os.path.join(folder, "proof")
    with open(path, "w") as f:
        f.write(proof)
    return dict(
        os.environ, AWS_WEB_IDENTITY_TOKEN_FILE=path, AWS_ROLE_ARN=os.environ["AWS_PUBLISH_ROLE"],
        AWS_ROLE_SESSION_NAME="urc-data", AWS_REGION="af-south-1",
    )


def aws(*args):
    with tempfile.TemporaryDirectory() as folder:
        return subprocess.run(["aws", *args], env=signed_in(folder), check=True, stdout=subprocess.PIPE, text=True).stdout


def list_photos():
    keys = json.loads(aws(
        "s3api", "list-objects-v2", "--bucket", os.environ["AWS_DATA_BUCKET"], "--prefix", PHOTOS,
        "--query", "Contents[].Key", "--output", "json",
    ) or "null") or []
    os.makedirs(os.path.dirname(PUBLISHED), exist_ok=True)
    with open(PUBLISHED, "w") as f:
        json.dump([key[len(PHOTOS):] for key in keys], f)
    print(f"{len(keys)} headshots already published")


def publish():
    bucket = os.environ["AWS_DATA_BUCKET"]
    # The photos first, so that the list never names one that is not there.
    aws("s3", "sync", os.path.join(OUT, "headshots"), f"s3://{bucket}/{PHOTOS}", "--size-only", "--exclude", "*", "--include", "*.jpg",
        "--cache-control", "public, max-age=2592000", "--only-show-errors")
    # The address answers with the new list after a minute at most.
    aws("s3", "cp", os.path.join(OUT, "urc.json"), f"s3://{bucket}/latest.json",
        "--cache-control", "public, max-age=60", "--content-type", "application/json", "--only-show-errors")
    print("published the new photos and the player list")


if __name__ == "__main__":
    commands = {"list": list_photos, "publish": publish}
    if len(sys.argv) != 2 or sys.argv[1] not in commands:
        sys.exit(__doc__)
    commands[sys.argv[1]]()
