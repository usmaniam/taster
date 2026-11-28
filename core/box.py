"""Box via the Sprites Box connector.

Per Fly's docs the connector can read, download, create folders and upload new
files/versions. Deletion, sharing changes and admin are NOT forwarded, which is
exactly the property Taster demonstrates."""
import json
import uuid

from . import config, gateway


def _b():
    return gateway.base("box")


def list_folder(folder_id=None):
    fid = folder_id or config.BOX_FOLDER_ID
    out, offset = [], 0
    while True:
        r = gateway.call(
            _b(), "GET",
            f"/2.0/folders/{fid}/items?limit=100&offset={offset}"
            "&fields=id,name,type,size,sha1,modified_at")
        entries = r.get("entries", [])
        out += [e for e in entries if e.get("type") == "file"]
        offset += len(entries)
        if not entries or offset >= r.get("total_count", 0):
            return out


def download(file_id):
    return gateway.call(_b(), "GET", f"/2.0/files/{file_id}/content", raw=True)


def _multipart(fields, filename, content):
    boundary = uuid.uuid4().hex
    parts = []
    for k, v in fields.items():
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"'
                     f"\r\n\r\n{v}\r\n".encode())
    parts.append(
        f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
        f'filename="{filename}"\r\nContent-Type: application/octet-stream'
        "\r\n\r\n".encode() + content + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


def upload(name, content, folder_id=None):
    """Upload a new file, or a new version if the name already exists."""
    fid = folder_id or config.BOX_FOLDER_ID
    attrs = json.dumps({"name": name, "parent": {"id": fid}})
    body, ctype = _multipart({"attributes": attrs}, name, content)
    try:
        return gateway.call(_b(), "POST", config.BOX_UPLOAD_PATH, data=body,
                            headers={"Content-Type": ctype})
    except gateway.GatewayError as e:
        if e.status != 409:
            raise
        try:
            existing = json.loads(e.body)["context_info"]["conflicts"]["id"]
        except (ValueError, KeyError, TypeError):
            raise e
        path = config.BOX_UPLOAD_PATH.replace("/content", f"/{existing}/content")
        body, ctype = _multipart({"attributes": json.dumps({"name": name})},
                                 name, content)
        return gateway.call(_b(), "POST", path, data=body,
                            headers={"Content-Type": ctype})


def delete(file_id):
    """The agent is allowed to TRY. The connector refuses (403)."""
    return gateway.call(_b(), "DELETE", f"/2.0/files/{file_id}")
