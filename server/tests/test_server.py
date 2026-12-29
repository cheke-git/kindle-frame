from __future__ import annotations

import io
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from server.app import create_app
from server.auth import AuthConfig
from server.dashboard_renderer import render_weather_png
from server.models import FrameConfig
from server.weather import DailyForecastItem, WeatherForecast


def _make_sample_jpeg(width: int = 1600, height: int = 1200) -> bytes:
    """Create a smooth RGB gradient image to exercise resizing & 16-level dithering."""
    img = Image.new("RGB", (width, height))
    pixels = img.load()
    for y in range(height):
        for x in range(width):
            pixels[x, y] = (x * 255 // width, y * 255 // height, ((x + y) * 127) // (width + height))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=92)
    return buf.getvalue()


def _client(tmp_path: Path) -> TestClient:
    app = create_app(data_dir=tmp_path / "data", enable_weather=False)
    return TestClient(app)


def test_admin_ui_and_default_manifest(tmp_path: Path) -> None:
    client = _client(tmp_path)

    ui = client.get("/")
    assert ui.status_code == 200
    assert "Kindle Frame" in ui.text

    res = client.get("/api/manifest.json")
    assert res.status_code == 200
    data = res.json()
    assert data["version"] == 1
    assert data["config"]["orientation"] == "portrait"
    assert data["config"]["refreshTimer"] == {"hours": 2, "minutes": 0}
    assert data["config"]["showPhotoOverlay"] is True
    assert data["config"]["photoOverlay"] == {"notes": True, "weather": True, "date": True}
    assert data["config"]["dashboardWidgets"] == {
        "time": True,
        "battery": True,
        "weather": True,
        "notes": True,
        "photoControls": True,
    }
    assert data["config"]["syncOnManualWake"] is True
    assert data["dashboard"]["latestNote"] is None
    assert data["photos"] == []


def test_photo_upload_dither_dimensions_reorder_and_delete(tmp_path: Path) -> None:
    client = _client(tmp_path)
    land_bytes = _make_sample_jpeg(800, 600)
    port_bytes = _make_sample_jpeg(600, 800)
    sq_bytes = _make_sample_jpeg(600, 600)

    # Upload landscape photo -> rotated 90 deg CW to 758x1024
    r1 = client.post(
        "/api/photos",
        files=[("files", ("sunset.jpg", land_bytes, "image/jpeg"))],
        data={"caption": "East Rock Sunset"},
    )
    assert r1.status_code == 201
    p1 = r1.json()["uploaded"][0]
    assert len(p1["sha256"]) == 64
    assert p1["caption"] == "East Rock Sunset"
    assert p1["naturalOrientation"] == "landscape"

    img_resp = client.get(p1["imageUrl"])
    assert img_resp.status_code == 200
    assert "immutable" in img_resp.headers["cache-control"]
    with Image.open(io.BytesIO(img_resp.content)) as p_img:
        assert p_img.size == (758, 1024)
        assert p_img.mode == "L"
        assert len(set(p_img.getdata())) <= 16

    # Web UI upright preview returns 1024x758 landscape
    upright_resp = client.get(p1["imageUrl"], params={"upright": 1})
    assert upright_resp.status_code == 200
    with Image.open(io.BytesIO(upright_resp.content)) as u_img:
        assert u_img.size == (1024, 758)

    # Upload square photo -> defaults to portrait
    rsq = client.post(
        "/api/photos",
        files=[("files", ("square.jpg", sq_bytes, "image/jpeg"))],
    )
    assert rsq.status_code == 201
    assert rsq.json()["uploaded"][0]["naturalOrientation"] == "portrait"

    # Reject non-image upload
    bad = client.post(
        "/api/photos",
        files=[("files", ("bad.txt", b"not an image", "text/plain"))],
    )
    assert bad.status_code == 400

    # Upload portrait photo and reorder
    r2 = client.post(
        "/api/photos",
        files=[("files", ("second.jpg", port_bytes, "image/jpeg"))],
        data={"caption": "Second"},
    )
    assert r2.status_code == 201
    p2 = r2.json()["uploaded"][0]
    assert p2["naturalOrientation"] == "portrait"

    reordered = client.patch("/api/photos/reorder", json={"order": [p2["id"], p1["id"]]})
    assert reordered.status_code == 200
    ids = [p["id"] for p in reordered.json()["photos"]]
    assert ids[0] == p2["id"] and ids[1] == p1["id"]

    # Delete first photo and verify media file is gone
    deleted = client.delete(f"/api/photos/{p1['id']}")
    assert deleted.status_code == 204
    assert client.get(p1["imageUrl"]).status_code == 404
    assert client.delete(f"/api/photos/{p1['id']}").status_code == 404


def test_notes_lifecycle(tmp_path: Path) -> None:
    client = _client(tmp_path)

    # Reject >500 chars
    too_long = client.post("/api/notes", json={"author": "Ezequiel", "text": "a" * 501})
    assert too_long.status_code == 422

    # Post 2 notes -> both unread, newest is latestNote
    r1 = client.post("/api/notes", json={"author": "Ezequiel", "text": "First note"})
    assert r1.status_code == 201
    n1 = r1.json()
    assert n1["read"] is False

    r2 = client.post("/api/notes", json={"author": "Ana", "text": "Don't forget coffee!"})
    assert r2.status_code == 201
    n2 = r2.json()

    manifest = client.get("/api/manifest.json").json()
    assert manifest["dashboard"]["unreadCount"] == 2
    assert manifest["dashboard"]["latestNote"]["id"] == n2["id"]

    # Messages PNG & text endpoints
    msg_txt = client.get("/api/kindle/messages.txt?page=0")
    assert msg_txt.status_code == 200
    assert f"ROW\t0\t{n2['id']}\t0" in msg_txt.text
    assert f"ROW\t1\t{n1['id']}\t0" in msg_txt.text

    msg_png = client.get("/api/kindle/messages.png?page=0")
    assert msg_png.status_code == 200
    with Image.open(io.BytesIO(msg_png.content)) as m_img:
        assert m_img.size == (758, 1024)
        assert m_img.mode == "L"

    # Mark newest read -> older unread becomes latestNote
    toggled = client.patch(f"/api/notes/{n2['id']}", json={"read": True})
    assert toggled.status_code == 200
    assert toggled.json()["read"] is True
    m2 = client.get("/api/manifest.json").json()
    assert m2["dashboard"]["unreadCount"] == 1
    assert m2["dashboard"]["latestNote"]["id"] == n1["id"]

    # Mark all read -> latestNote becomes None, overlay shrinks to single-row meta bar
    all_read = client.post("/api/notes/mark-all-read")
    assert all_read.status_code == 200
    assert all_read.json()["markedRead"] == 1
    m3 = client.get("/api/manifest.json").json()
    assert m3["dashboard"]["unreadCount"] == 0
    assert m3["dashboard"]["latestNote"] is None

    ov_no_notes = client.get("/api/kindle/overlay.png")
    assert ov_no_notes.status_code == 200
    with Image.open(io.BytesIO(ov_no_notes.content)) as ov_img:
        assert ov_img.size == (758, 74)

    # Mark unread again works
    unread_again = client.patch(f"/api/notes/{n2['id']}", json={"read": False})
    assert unread_again.status_code == 200
    assert client.get("/api/manifest.json").json()["dashboard"]["unreadCount"] == 1

    # Delete single note & clear all
    assert client.delete(f"/api/notes/{n1['id']}").status_code == 204
    assert client.delete("/api/notes").status_code == 204
    assert client.get("/api/manifest.json").json()["dashboard"]["notes"] == []


def test_config_patch_validation_and_last_write_wins(tmp_path: Path) -> None:
    client = _client(tmp_path)

    # Reject 0h 0m timer
    bad_timer = client.patch(
        "/api/config",
        json={"refreshTimer": {"hours": 0, "minutes": 0}},
    )
    assert bad_timer.status_code == 422

    # Apply a newer update
    newer = client.patch(
        "/api/config",
        json={
            "configUpdatedAt": "2099-01-01T12:00:00Z",
            "orientation": "landscape",
            "refreshTimer": {"hours": 1, "minutes": 30},
            "photoOverlay": {"weather": False},
            "dashboardWidgets": {"battery": False},
        },
    )
    assert newer.status_code == 200
    body = newer.json()
    assert body["applied"] is True
    assert body["config"]["orientation"] == "landscape"
    assert body["config"]["refreshTimer"] == {"hours": 1, "minutes": 30}
    assert body["config"]["photoOverlay"] == {"notes": True, "weather": False, "date": True}
    assert body["config"]["dashboardWidgets"]["battery"] is False
    assert body["config"]["dashboardWidgets"]["time"] is True

    # Stale timestamp should NOT overwrite newer config
    stale = client.patch(
        "/api/config",
        json={
            "configUpdatedAt": "2020-01-01T00:00:00Z",
            "orientation": "portrait",
        },
    )
    assert stale.status_code == 200
    assert stale.json()["applied"] is False
    assert stale.json()["config"]["orientation"] == "landscape"


def test_kindle_sync_text_endpoint(tmp_path: Path) -> None:
    client = _client(tmp_path)
    jpg_bytes = _make_sample_jpeg(400, 300)
    up = client.post(
        "/api/photos",
        files=[("files", ("a.jpg", jpg_bytes, "image/jpeg"))],
        data={"caption": "Test"},
    )
    photo = up.json()["uploaded"][0]
    client.post("/api/notes", json={"author": "Ezequiel", "text": "Line 1\nLine 2"})

    resp = client.get("/api/kindle/sync.txt")
    assert resp.status_code == 200
    text = resp.text
    assert "KV\tREFRESH_SECONDS\t7200" in text
    assert "KV\tDW_TIME\t1" in text
    assert "KV\tDW_PHOTO_CONTROLS\t1" in text
    assert "KV\tNOTE_AUTHOR\tEzequiel" in text
    assert "KV\tNOTE_TEXT\tLine 1 Line 2" in text
    assert f"PHOTO\t{photo['id']}\t{photo['sha256']}\t{photo['imageUrl']}" in text


def test_kindle_dashboard_png_endpoint(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.post("/api/notes", json={"author": "Ezequiel", "text": "Looking sharp!"})

    resp = client.get(
        "/api/kindle/dashboard.png",
        params={
            "battery": "88",
            "charging": 1,
            "syncStatus": "Synced",
            "lastSync": "18:45",
            "orientation": "landscape",
            "refreshHours": 1,
            "refreshMinutes": 15,
        },
    )
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(resp.content)) as img:
        assert img.size == (758, 1024)
        assert img.mode == "L"


def test_kindle_overlay_png_endpoint(tmp_path: Path) -> None:
    client = _client(tmp_path)
    client.post("/api/notes", json={"author": "Ezequiel", "text": "Have a great day!"})
    client.post("/api/notes", json={"author": "Ana", "text": "Second unread message!"})

    # Bottom Date/Weather bar (no caption -> 74px)
    resp = client.get("/api/kindle/overlay.png")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    with Image.open(io.BytesIO(resp.content)) as img:
        assert img.size == (758, 74)
        assert img.mode == "L"

    # With a photo caption -> 106px (1 smaller caption line above Date | Weather)
    up = client.post(
        "/api/photos",
        files=[("files", ("cap.jpg", _make_sample_jpeg(400, 600), "image/jpeg"))],
        data={"caption": "Summer in New Haven"},
    )
    cap_pid = up.json()["uploaded"][0]["id"]
    cap_ov = client.get("/api/kindle/overlay.png", params={"photoId": cap_pid})
    assert cap_ov.status_code == 200
    with Image.open(io.BytesIO(cap_ov.content)) as img:
        assert img.size == (758, 106)
        assert img.mode == "L"

    # Landscape bottom bar rotated 90 deg CW along left edge
    land = client.get("/api/kindle/overlay.png", params={"orientation": "landscape"})
    assert land.status_code == 200
    with Image.open(io.BytesIO(land.content)) as img:
        assert img.size == (74, 1024)
        assert img.mode == "L"

    # Centered unread message card (portrait & landscape)
    nc = client.get("/api/kindle/note_card.png")
    assert nc.status_code == 200
    with Image.open(io.BytesIO(nc.content)) as img:
        assert img.size == (686, 192)
        assert img.mode == "L"

    nc_land = client.get("/api/kindle/note_card.png", params={"orientation": "landscape"})
    assert nc_land.status_code == 200
    with Image.open(io.BytesIO(nc_land.content)) as img:
        assert img.size == (192, 800)
        assert img.mode == "L"

    # Hidden when showPhotoOverlay=0
    hidden = client.get("/api/kindle/overlay.png", params={"showPhotoOverlay": 0})
    assert hidden.status_code == 204
    assert client.get("/api/kindle/note_card.png", params={"showPhotoOverlay": 0}).status_code == 204

    # Note card disappears once all notes are marked read
    client.post("/api/notes/mark-all-read")
    assert client.get("/api/kindle/note_card.png").status_code == 204


def test_bw_presets_and_preview_endpoint(tmp_path: Path) -> None:
    client = _client(tmp_path)
    land_bytes = _make_sample_jpeg(800, 600)

    # All 5 presets render valid upright 1024x758 <=16-level E-Ink previews
    digests = set()
    for preset in ("balanced", "vivid", "soft", "noir", "bright"):
        resp = client.post(
            "/api/photos/preview",
            files={"file": ("test.jpg", land_bytes, "image/jpeg")},
            data={"preset": preset},
        )
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"
        with Image.open(io.BytesIO(resp.content)) as img:
            assert img.size == (1024, 758)
            assert img.mode == "L"
            assert len(set(img.getdata())) <= 16
        digests.add(resp.content)

    # Presets should actually produce distinct outputs
    assert len(digests) >= 4

    # Invalid preset returns 400
    bad = client.post(
        "/api/photos/preview",
        files={"file": ("test.jpg", land_bytes, "image/jpeg")},
        data={"preset": "sepia"},
    )
    assert bad.status_code == 400


def test_password_and_kindle_token_auth(tmp_path: Path) -> None:
    auth = AuthConfig(admin_password="my-secret-password", kindle_token="kindle-device-token")
    app = create_app(data_dir=tmp_path / "data", enable_weather=False, auth_config=auth)
    client = TestClient(app)

    # Health & status are public; API & manifest require auth
    assert client.get("/api/health").json()["authEnabled"] is True
    assert client.get("/api/auth/status").json() == {"protected": True, "authenticated": False}
    assert client.get("/api/manifest.json").status_code == 401
    assert client.get("/api/kindle/sync.txt").status_code == 401

    # Wrong password rejected
    assert client.post("/api/auth/login", json={"password": "wrong"}).status_code == 401

    # Correct password sets session cookie and unlocks API
    login = client.post("/api/auth/login", json={"password": "my-secret-password"})
    assert login.status_code == 200
    assert client.get("/api/auth/status").json() == {"protected": True, "authenticated": True}
    assert client.get("/api/manifest.json").status_code == 200

    # Logout locks again
    assert client.post("/api/auth/logout").status_code == 200
    assert client.get("/api/manifest.json").status_code == 401

    # Kindle Bearer token works without cookies
    headers = {"Authorization": "Bearer kindle-device-token"}
    assert client.get("/api/kindle/sync.txt", headers=headers).status_code == 200
    assert client.get("/api/kindle/dashboard.png", headers=headers).status_code == 200
    assert client.get("/api/kindle/sync.txt", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_guest_invites_quota_isolation_and_priority_flag(tmp_path: Path) -> None:
    auth = AuthConfig(admin_password="admin-pw", kindle_token="kindle-tok")
    app = create_app(data_dir=tmp_path / "data", enable_weather=False, auth_config=auth)
    admin = TestClient(app)
    guest = TestClient(app)

    # Admin logs in and uploads 1 admin photo + creates a guest invite (maxPhotos=2)
    assert admin.post("/api/auth/login", json={"password": "admin-pw"}).status_code == 200
    sample_jpg = _make_sample_jpeg(500, 700)
    admin_up = admin.post(
        "/api/photos",
        files=[("files", ("admin.jpg", sample_jpg, "image/jpeg"))],
        data={"caption": "Admin photo"},
    )
    assert admin_up.status_code == 201
    admin_pid = admin_up.json()["uploaded"][0]["id"]

    inv_resp = admin.post("/api/invites", json={"name": "Mom", "maxPhotos": 2})
    assert inv_resp.status_code == 201
    inv = inv_resp.json()
    code = inv["code"]

    # Guest page HTML loads without admin password
    assert guest.get(f"/invite/{code}").status_code == 200

    # Guest sees 0/2 photos and CANNOT see admin's photo
    g_info = guest.get(f"/api/invite/{code}")
    assert g_info.status_code == 200
    assert g_info.json()["invite"]["name"] == "Mom"
    assert g_info.json()["photos"] == []
    assert guest.get(f"/api/invite/{code}/media/{admin_pid}.png").status_code == 403
    assert guest.delete(f"/api/invite/{code}/photos/{admin_pid}").status_code == 403

    # Guest previews & uploads 2 photos (reaching quota=2)
    prev = guest.post(
        f"/api/invite/{code}/preview",
        files={"file": ("g1.jpg", sample_jpg, "image/jpeg")},
        data={"preset": "vivid"},
    )
    assert prev.status_code == 200

    g1 = guest.post(
        f"/api/invite/{code}/photos",
        files={"file": ("g1.jpg", sample_jpg, "image/jpeg")},
        data={"caption": "From Mom 1", "preset": "balanced"},
    )
    assert g1.status_code == 201
    g1_id = g1.json()["uploaded"]["id"]
    assert g1.json()["uploaded"]["uploadedBy"] == "Mom"

    g2 = guest.post(
        f"/api/invite/{code}/photos",
        files={"file": ("g2.jpg", sample_jpg, "image/jpeg")},
        data={"caption": "From Mom 2"},
    )
    assert g2.status_code == 201

    # 3rd upload hits quota -> 409 Conflict
    g3 = guest.post(
        f"/api/invite/{code}/photos",
        files={"file": ("g3.jpg", sample_jpg, "image/jpeg")},
    )
    assert g3.status_code == 409

    # Guest can view their own media & delete one to free a slot
    assert guest.get(f"/api/invite/{code}/media/{g1_id}.png").status_code == 200
    assert guest.delete(f"/api/invite/{code}/photos/{g1_id}").status_code == 204
    assert len(guest.get(f"/api/invite/{code}").json()["photos"]) == 1

    # Sync feed marks admin photo isGuest=0 and guest photo isGuest=1
    sync_txt = admin.get(
        "/api/kindle/sync.txt",
        headers={"Authorization": "Bearer kindle-tok"},
    ).text
    assert f"PHOTO\t{admin_pid}\t" in sync_txt
    g2_id = g2.json()["uploaded"]["id"]
    lines = [ln for ln in sync_txt.splitlines() if ln.startswith("PHOTO\t")]
    by_id = {ln.split("\t")[1]: ln.split("\t") for ln in lines}
    assert by_id[admin_pid][-1] == "0"
    assert by_id[g2_id][-1] == "1"

    # Pausing invite blocks uploads with 403
    assert admin.patch(f"/api/invites/{inv['id']}", json={"active": False}).status_code == 200
    blocked = guest.post(
        f"/api/invite/{code}/photos",
        files={"file": ("g4.jpg", sample_jpg, "image/jpeg")},
    )
    assert blocked.status_code == 403

    # Deleting invite revokes link (404) while KEEPING Mom's photo on the frame for Admin
    assert admin.delete(f"/api/invites/{inv['id']}").status_code == 204
    assert guest.get(f"/api/invite/{code}").status_code == 404
    remaining_ids = [p["id"] for p in admin.get("/api/manifest.json").json()["photos"]]
    assert g2_id in remaining_ids


def test_multicity_10day_weather_endpoint_and_renderer(tmp_path: Path) -> None:
    client = _client(tmp_path)

    # Configure multiple cities (including a duplicate of primary that should deduplicate)
    patch = client.patch(
        "/api/config",
        json={
            "weatherLocation": "New Haven, CT",
            "weatherLocations": ["Miami, FL", "Tokyo, Japan", "new haven, ct"],
        },
    )
    assert patch.status_code == 200
    assert patch.json()["config"]["weatherLocations"] == ["Miami, FL", "Tokyo, Japan", "new haven, ct"]

    # sync.txt reports deduplicated WEATHER_CITY_COUNT = 3
    sync_txt = client.get("/api/kindle/sync.txt").text
    assert "KV\tWEATHER_CITY_COUNT\t3" in sync_txt

    # /api/kindle/weather.png returns valid 758x1024 grayscale PNG for any city index (even offline)
    for idx in (0, 1, 2, 5):
        resp = client.get("/api/kindle/weather.png", params={"city": idx})
        assert resp.status_code == 200
        assert resp.headers["content-type"] == "image/png"
        with Image.open(io.BytesIO(resp.content)) as img:
            assert img.size == (758, 1024)
            assert img.mode == "L"

    # Full populated 10-day forecast renders cleanly with icons & temperature range bars
    codes = [0, 2, 3, 45, 61, 73, 95, 1, 80, 0]
    days = [
        DailyForecastItem(
            date=f"2026-12-{20 + i:02d}",
            weather_code=codes[i],
            condition="Clear" if codes[i] == 0 else "Rain",
            high_f=40 + i,
            low_f=25 + i,
            high_c=4 + i,
            low_c=-4 + i,
            precip_prob=i * 10,
            uv_max=2.5,
        )
        for i in range(10)
    ]
    fc = WeatherForecast(
        location="Miami, FL",
        resolved_name="Miami, Florida",
        available=True,
        weather_code=2,
        condition="Partly Cloudy",
        temp_f=74,
        temp_c=23,
        feels_like_f=76,
        feels_like_c=24,
        humidity=68,
        wind_mph=11,
        wind_kmh=18,
        uv_max=6.2,
        sunrise="07:04",
        sunset="17:42",
        days=days,
        fetched_at="22:15 UTC",
    )
    png_bytes = render_weather_png(FrameConfig(), fc, city_index=1, total_cities=3)
    with Image.open(io.BytesIO(png_bytes)) as img:
        assert img.size == (758, 1024)
        assert img.mode == "L"







