"""Tests for sticky, movable, and groupable custom IBT channel layouts."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.cars import infer_car_group
from app.main import app
from tests.conftest import build_synthetic_ibt


def test_infer_car_group_classifications() -> None:
    """Verify car group classification across GT3, NASCAR, Prototypes, Open Wheel, and fallback."""
    assert infer_car_group("fordmustanggt3", "Ford Mustang GT3", discipline="gt3") == ("gt3", "GT3")
    assert infer_car_group("ferrari296gt3", "Ferrari 296 GT3") == ("gt3", "GT3")
    assert infer_car_group("stockcars fordmustang2024", "NASCAR Cup Mustang", discipline="nascar_nextgen") == (
        "nascar",
        "NASCAR / Stock Cars",
    )
    assert infer_car_group("trucks silverado2019", "NASCAR Truck Chevrolet Silverado") == (
        "nascar",
        "NASCAR / Stock Cars",
    )
    assert infer_car_group("dallarap217", "Dallara P217 LMP2") == ("prototype", "Prototypes (GTP / LMP)")
    assert infer_car_group("dallarair18", "Dallara IR18") == ("open_wheel", "Open Wheel / Formula")
    assert infer_car_group("custom_mod_car", "Mystery Car") == ("other", "Other Cars")


def test_ibt_layouts_crud_and_validation(temp_db: Path) -> None:
    """Create, list, update, delete saved IBT layouts and reject invalid payloads."""
    client = TestClient(app)

    # Validation error: empty panels
    bad = client.post(
        "/api/ibt/layouts",
        json={
            "name": "Empty",
            "scope_type": "default",
            "scope_value": "",
            "panels": [],
        },
    )
    assert bad.status_code == 400

    # Validation error: car_group without scope_value
    bad_scope = client.post(
        "/api/ibt/layouts",
        json={
            "name": "Missing Group",
            "scope_type": "car_group",
            "scope_value": "",
            "panels": [{"id": "p1", "channels": ["Speed"]}],
        },
    )
    assert bad_scope.status_code == 400

    # Create default, car_group, and car layouts
    r_def = client.post(
        "/api/ibt/layouts",
        json={
            "name": "All Cars Braking",
            "scope_type": "default",
            "scope_value": "",
            "panels": [
                {"id": "p1", "title": "Speed", "channels": ["Speed"]},
                {"id": "p2", "title": "Pedals", "channels": ["Throttle", "Brake"]},
            ],
        },
    )
    assert r_def.status_code == 200
    id_def = r_def.json()["layout"]["id"]

    r_grp = client.post(
        "/api/ibt/layouts",
        json={
            "name": "GT3 Aero",
            "scope_type": "car_group",
            "scope_value": "gt3",
            "panels": [{"id": "p1", "channels": ["LFrideHeight", "RFrideHeight"]}],
        },
    )
    assert r_grp.status_code == 200
    id_grp = r_grp.json()["layout"]["id"]

    r_car = client.post(
        "/api/ibt/layouts",
        json={
            "name": "Mustang Specific",
            "scope_type": "car",
            "scope_value": "fordmustanggt3",
            "panels": [{"id": "p1", "channels": ["YawRate", "LatAccel"]}],
        },
    )
    assert r_car.status_code == 200
    id_car = r_car.json()["layout"]["id"]

    # Listing filtered to Mustang GT3 returns car -> car_group -> default
    listed = client.get("/api/ibt/layouts", params={"car_path": "fordmustanggt3", "car_group": "gt3"})
    assert listed.status_code == 200
    layouts = listed.json()["layouts"]
    assert [l["id"] for l in layouts] == [id_car, id_grp, id_def]

    # Listing for a different car group (nascar) excludes gt3 and mustang layouts
    listed_nascar = client.get("/api/ibt/layouts", params={"car_path": "trucks silverado2019", "car_group": "nascar"})
    assert listed_nascar.status_code == 200
    assert [l["id"] for l in listed_nascar.json()["layouts"]] == [id_def]

    # Update layout name & panels
    upd = client.put(
        f"/api/ibt/layouts/{id_def}",
        json={
            "name": "Updated All Cars",
            "panels": [{"id": "p1", "channels": ["Speed", "SteeringWheelAngle"]}],
        },
    )
    assert upd.status_code == 200
    assert upd.json()["layout"]["name"] == "Updated All Cars"
    assert upd.json()["layout"]["panels"][0]["channels"] == ["Speed", "SteeringWheelAngle"]

    # Delete layout
    del_resp = client.delete(f"/api/ibt/layouts/{id_car}")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True
    assert client.delete(f"/api/ibt/layouts/{id_car}").status_code == 404


def test_sticky_active_layout_priority_and_mode_isolation(temp_db: Path) -> None:
    """Verify car -> car_group -> default resolution, revert via DELETE, and channels vs overlay isolation."""
    client = TestClient(app)

    # Save default channels sticky layout
    assert (
        client.put(
            "/api/ibt/layouts/active",
            json={
                "mode": "channels",
                "scope_type": "default",
                "scope_value": "",
                "panels": [{"id": "d1", "channels": ["Speed"]}],
            },
        ).status_code
        == 200
    )

    # Save car_group channels sticky layout
    assert (
        client.put(
            "/api/ibt/layouts/active",
            json={
                "mode": "channels",
                "scope_type": "car_group",
                "scope_value": "gt3",
                "panels": [{"id": "g1", "channels": ["LFrideHeight", "RFrideHeight"]}],
            },
        ).status_code
        == 200
    )

    # Save car channels sticky layout
    assert (
        client.put(
            "/api/ibt/layouts/active",
            json={
                "mode": "channels",
                "scope_type": "car",
                "scope_value": "fordmustanggt3",
                "panels": [{"id": "c1", "channels": ["Throttle", "Brake"]}],
            },
        ).status_code
        == 200
    )

    # Save separate overlay sticky layout for default
    assert (
        client.put(
            "/api/ibt/layouts/active",
            json={
                "mode": "overlay",
                "scope_type": "default",
                "scope_value": "",
                "panels": [{"id": "o1", "channels": ["Speed", "SteeringWheelAngle"]}],
            },
        ).status_code
        == 200
    )

    # Mustang GT3 resolves to car-level for channels, default-level for overlay
    res1 = client.get("/api/ibt/layouts", params={"car_path": "fordmustanggt3", "car_group": "gt3"}).json()
    assert res1["active_channels"]["scope_type"] == "car"
    assert res1["active_channels"]["panels"][0]["channels"] == ["Throttle", "Brake"]
    assert res1["active_overlay"]["scope_type"] == "default"
    assert res1["active_overlay"]["panels"][0]["channels"] == ["Speed", "SteeringWheelAngle"]

    # Another GT3 car resolves to car_group
    res2 = client.get("/api/ibt/layouts", params={"car_path": "ferrari296gt3", "car_group": "gt3"}).json()
    assert res2["active_channels"]["scope_type"] == "car_group"
    assert res2["active_channels"]["panels"][0]["channels"] == ["LFrideHeight", "RFrideHeight"]

    # Revert Mustang car override -> falls back to gt3 group
    clr = client.delete(
        "/api/ibt/layouts/active",
        params={"mode": "channels", "scope_type": "car", "scope_value": "fordmustanggt3"},
    )
    assert clr.status_code == 200
    assert clr.json()["cleared"] is True

    res3 = client.get("/api/ibt/layouts", params={"car_path": "fordmustanggt3", "car_group": "gt3"}).json()
    assert res3["active_channels"]["scope_type"] == "car_group"
    assert res3["active_channels"]["panels"][0]["channels"] == ["LFrideHeight", "RFrideHeight"]


def test_ibt_overview_includes_layouts_and_more_than_8_channels(tmp_path: Path, temp_db: Path) -> None:
    """Verify IBT overview returns car_group, panelized presets, saved/active layouts, and >8 channels fetch."""
    syn = build_synthetic_ibt(tmp_path / "gt3_layouts.ibt")
    client = TestClient(app)

    sid = client.post("/api/sessions/import", json={"file_path": str(syn)}).json()["session_id"]

    # Save a default view and sticky active layout
    client.post(
        "/api/ibt/layouts",
        json={
            "name": "My Sticky GT3 View",
            "scope_type": "car_group",
            "scope_value": "gt3",
            "panels": [
                {"id": "s1", "channels": ["Speed"]},
                {"id": "s2", "channels": ["Throttle", "Brake"]},
            ],
            "is_default_for_scope": True,
            "active_mode": "channels",
        },
    )

    ov = client.get(f"/api/sessions/{sid}/ibt/overview")
    assert ov.status_code == 200
    ov_data = ov.json()
    assert ov_data["session"]["car_group"] == "gt3"
    assert ov_data["session"]["car_group_label"] == "GT3"
    assert len(ov_data["presets"]) >= 1
    assert "panels" in ov_data["presets"][0]
    assert len(ov_data["saved_layouts"]) == 1
    assert ov_data["active_layouts"]["channels"]["panels"][1]["channels"] == ["Throttle", "Brake"]

    # Request 10 channels in one call (previously capped at 8)
    ten_channels = [
        "Speed",
        "Throttle",
        "Brake",
        "SteeringWheelAngle",
        "YawRate",
        "LatAccel",
        "LongAccel",
        "LFrideHeight",
        "RFrideHeight",
        "LRrideHeight",
    ]
    ch_resp = client.get(
        f"/api/sessions/{sid}/ibt/channels",
        params={"lap_number": 1, "channels": ",".join(ten_channels)},
    )
    assert ch_resp.status_code == 200
    returned_channels = ch_resp.json()["channels"]
    assert len(returned_channels) == 10


def test_default_layout_saves_without_name(temp_db: Path) -> None:
    """Saving a Default (All Cars) view without typing a name should succeed and auto-name it."""
    client = TestClient(app)
    resp = client.post(
        "/api/ibt/layouts",
        json={
            "name": "",
            "scope_type": "default",
            "scope_value": "",
            "panels": [{"id": "p1", "channels": ["Speed"]}],
            "is_default_for_scope": False,
        },
    )
    assert resp.status_code == 200
    layout = resp.json()["layout"]
    assert layout["name"] == "Default View"
    assert layout["is_default_for_scope"] is True
