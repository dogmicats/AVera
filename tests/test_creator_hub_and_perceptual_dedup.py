"""Comprehensive tests for Category-First Onboarding, Creator Hub (Knife 1), and
Local Perceptual Video Deduplication (Knife 2) using REAL ffmpeg-generated videos.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings
from server.domains.creators import clean_selfie_filename, detect_watermark_penalty, parse_sidecar_social_meta
from server.media.classifier import CONTENT_TYPE_META, classify_media_item
from server.media.vhash import compare_video_fingerprints, compute_video_vhash


def _make_app(tmp_path: Path) -> tuple[TestClient, dict[str, str]]:
    settings = AveraSettings(
        db_dir=tmp_path / "db",
        assets_dir=tmp_path / "assets",
        plugins_dir=tmp_path / "plugins",
        signing_secret="test-creator-dedup-secret-key-0123456789",
        cookie_secure=False,
        sandbox_mode=True,
        sandbox_limit=0,
        watchdog_interval_sec=3600.0,
    )
    app = create_app(settings)
    client = TestClient(app)
    r_setup = client.post("/api/v1/auth/setup", json={"username": "admin", "password": "Password123!"})
    assert r_setup.status_code == 200, r_setup.text
    r_login = client.post("/api/v1/auth/login", json={"username": "admin", "password": "Password123!"})
    assert r_login.status_code == 200, r_login.text
    hdrs = {"X-AVera-CSRF": r_login.json()["csrf_token"]}
    return client, hdrs


def _run_ffmpeg(args: list[str]) -> None:
    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg, "ffmpeg must be available on PATH for real perceptual dedup tests"
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-y", *args],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, f"ffmpeg failed: {proc.stderr.decode('utf-8', 'ignore')}"


def _generate_synthetic_dedup_videos(out_dir: Path) -> dict[str, Path]:
    """Generate 5 real MP4 videos with rich spatial gradients to test all 3 perceptual dedup modes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    orig = out_dir / "XYHH_原版高清_无水印_黑丝酒店.mp4"
    reenc = out_dir / "91原创_水印_压缩版_随机改名_8812.mp4"
    intro_file = out_dir / "_tmp_intro.mp4"
    intro_shifted = out_dir / "带澳门赌博片头_完全改名_abc99.mp4"
    part_a = out_dir / "_tmp_part_a.mp4"
    part_b = out_dir / "_tmp_part_b.mp4"
    compilation = out_dir / "2025国产精选大合集_vol9.mp4"
    distinct = out_dir / "完全不同的人_户外风景.mp4"

    # 1. Original 720p high-bitrate video (14s): dynamic moving testsrc2 with shifting color/timecode
    _run_ffmpeg([
        "-f", "lavfi", "-i", "testsrc2=size=1280x720:rate=24:duration=14",
        "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "2200k", "-pix_fmt", "yuv420p",
        str(orig),
    ])

    # 2. Re-encoded 360p low-bitrate + corner watermark box + totally different filename
    _run_ffmpeg([
        "-i", str(orig),
        "-vf", "scale=640:360,drawbox=x=iw-110:y=6:w=104:h=22:color=white@0.95:t=fill",
        "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "350k", "-pix_fmt", "yuv420p",
        str(reenc),
    ])

    # 3. Prepended 4s gambling/ad intro + original (total 18s; 18 < 14*1.4=19.6 -> intro_shifted!)
    _run_ffmpeg([
        "-f", "lavfi", "-i", "smptebars=size=640x360:rate=24:duration=4",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        str(intro_file),
    ])
    _run_ffmpeg([
        "-i", str(intro_file),
        "-i", str(reenc),
        "-filter_complex", "[0:v:0][1:v:0]concat=n=2:v=1:a=0[v]",
        "-map", "[v]",
        "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "400k", "-pix_fmt", "yuv420p",
        str(intro_shifted),
    ])

    # 4. Compilation (6s mandelbrot + 14s original + 6s life = 26s; 26 >= 14*1.4 -> subclip_in_compilation!)
    _run_ffmpeg([
        "-f", "lavfi", "-i", "mandelbrot=size=640x360:rate=24:end_pts=144",
        "-t", "6",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        str(part_a),
    ])
    _run_ffmpeg([
        "-f", "lavfi", "-i", "life=size=640x360:rate=24:mold=10:ratio=0.3:life_color=0x00ff88:death_color=0x331155",
        "-t", "6",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        str(part_b),
    ])
    _run_ffmpeg([
        "-i", str(part_a),
        "-i", str(reenc),
        "-i", str(part_b),
        "-filter_complex", "[0:v:0][1:v:0][2:v:0]concat=n=3:v=1:a=0[v]",
        "-map", "[v]",
        "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "500k", "-pix_fmt", "yuv420p",
        str(compilation),
    ])

    # 5. Distinct video (14s mandelbrot zoom — totally different scene)
    _run_ffmpeg([
        "-f", "lavfi", "-i", "mandelbrot=size=640x360:rate=24:end_pts=336",
        "-t", "14",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        str(distinct),
    ])

    for tmp in (intro_file, part_a, part_b):
        tmp.unlink(missing_ok=True)

    return {
        "orig": orig,
        "reenc": reenc,
        "intro_shifted": intro_shifted,
        "compilation": compilation,
        "distinct": distinct,
    }


def test_01_category_profiles_and_selfie_vs_studio_isolation(tmp_path: Path):
    """8 canonical content types keep cn (国产厂牌) & cn_selfie (国产自拍/网黄) cleanly separated."""
    assert set(CONTENT_TYPE_META.keys()) == {
        "jav", "fc2", "anime", "cn", "cn_selfie", "western", "comic_3d", "clip",
    }
    assert CONTENT_TYPE_META["cn_selfie"]["creator_centric"] is True
    assert CONTENT_TYPE_META["cn_selfie"]["perceptual_dedup"] is True
    assert CONTENT_TYPE_META["cn"]["scraper_mode"] == "cn_studio"

    # Studio code stays `cn`; Twitter/selfie file goes to `cn_selfie`
    assert classify_media_item(file_path="/media/国产/MD-0234.mp4").content_type == "cn"
    assert classify_media_item(file_path="/media/国产自拍/XYHH_推特福利.mp4").content_type == "cn_selfie"
    # Library dir_default_type="cn_selfie" locks everything in that directory
    assert classify_media_item(
        file_path="/media/misc/01.mp4",
        dir_default_type="cn_selfie",
    ).content_type == "cn_selfie"

    # Clean chaotic uploader filename & detect watermarks
    cleaned = clean_selfie_filename("【91大神转发】推特@xyhh_黑丝_酒店_高清无水印_720p")
    assert "91大神转发" not in cleaned["clean_title"]
    assert "黑丝" in cleaned["tags"]
    assert "酒店" in cleaned["tags"]
    assert detect_watermark_penalty("91_带水印_压缩版.mp4") > detect_watermark_penalty("原版高清_无水印.mp4")

    # Sidecar yt-dlp / gallery-dl .info.json & .txt absorption
    vid = tmp_path / "sample_tweet.mp4"
    vid.write_bytes(b"fake")
    (tmp_path / "sample_tweet.info.json").write_text(
        json.dumps({
            "uploader": "小樱花花",
            "uploader_id": "xyhh_real",
            "extractor_key": "Twitter",
            "title": "周末黑丝自拍 #黑丝 #酒店",
            "upload_date": "20250412",
            "tags": ["旗袍", "自拍"],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    meta = parse_sidecar_social_meta(vid)
    assert meta["creator"] == "小樱花花"
    assert meta["social_handle"] == "@xyhh_real"
    assert meta["platform"] == "twitter"
    assert meta["release_date"] == "2025-04-12"
    assert "黑丝" in meta["tags"] and "旗袍" in meta["tags"]


def test_02_creator_hub_alias_claim_cold_start_and_sidecar(tmp_path: Path):
    """End-to-end Creator Hub: category-first onboarding, cold-start suggestions, alias auto-claim & retroactive claim."""
    client, hdrs = _make_app(tmp_path)
    selfie_dir = tmp_path / "cn_selfie_lib"
    (selfie_dir / "XYHH 2024合集").mkdir(parents=True)

    # 3 chaotic XYHH videos (1 in folder, 1 lowercase filename, 1 with sidecar .info.json)
    f1 = selfie_dir / "XYHH 2024合集" / "01.mp4"
    f2 = selfie_dir / "【推特转发】xyhh_黑丝酒店_1080p.mp4"
    f3 = selfie_dir / "小樱花花_旗袍私拍.mp4"
    f4 = selfie_dir / "MOMO_居家自拍_01.mp4"
    f5 = selfie_dir / "MOMO_居家自拍_02.mp4"
    for idx, p in enumerate((f1, f2, f3, f4, f5), start=1):
        # Distinct non-zero bytes so OSHash doesn't collide
        p.write_bytes(bytes([idx * 17 % 251]) * 4096 + f"video-{idx}".encode())

    (selfie_dir / "小樱花花_旗袍私拍.info.json").write_text(
        json.dumps({
            "uploader": "小樱花花",
            "uploader_id": "xyhh",
            "extractor_key": "Twitter",
            "description": "今日旗袍自拍 #旗袍 #黑丝",
            "upload_date": "20250501",
        }, ensure_ascii=False),
        encoding="utf-8",
    )

    # Category-first storage mount: lock directory as `cn_selfie`
    r = client.post("/api/v1/libraries", headers=hdrs, json={
        "library_key": "selfie-local",
        "name": "国产网黄自拍库",
        "provider": "local",
        "root_path": str(selfie_dir),
        "config": {"default_content_type": "cn_selfie", "show_as_media_library": True},
    })
    assert r.status_code == 200, r.text

    # Scan library
    s = client.post("/api/v1/libraries/selfie-local/scan", headers=hdrs)
    assert s.status_code == 200, s.text
    s_data = s.json()
    assert s_data["items_upserted"] == 5

    # None of these cn_selfie files should pollute the JAV triage inbox!
    triage = client.get("/api/v1/triage/inbox").json()
    assert triage["total"] == 0

    # Cold-start clustering should automatically surface `MOMO` as suggested creator!
    sug = client.get("/api/v1/creators/suggestions?min_count=2").json()
    tokens = {x["name"].upper() for x in sug["items"]}
    assert "MOMO" in tokens

    # Create Creator `XYHH` with aliases `xyhh`, `小樱花花`, `@xyhh` -> retroactively claims all 3 files!
    cr = client.post("/api/v1/creators", headers=hdrs, json={
        "name": "XYHH",
        "creator_kind": "cn_selfie",
        "aliases": ["xyhh", "小樱花花", "@xyhh"],
        "social_handle": "@xyhh",
        "platform": "twitter",
        "retroactive_claim": True,
    })
    assert cr.status_code == 200, cr.text
    cr_data = cr.json()
    assert cr_data["claimed_count"] == 3

    # Verify Creator Hub list & detail
    lst = client.get("/api/v1/creators?creator_kind=creators").json()
    xyhh_cards = [c for c in lst["items"] if c["name"] == "XYHH"]
    assert len(xyhh_cards) == 1
    assert xyhh_cards[0]["item_count"] == 3

    det = client.get(f"/api/v1/creators/{cr_data['creator_id']}").json()
    assert det["creator"]["item_count"] == 3

    # Now drop a brand-new 4th XYHH file & re-scan -> auto-claimed at scan time!
    f6 = selfie_dir / "【新搬运】xyhh_白丝晚安.mp4"
    f6.write_bytes(b"\x99" * 4096 + b"new-xyhh-4")
    s2 = client.post("/api/v1/libraries/selfie-local/scan", headers=hdrs)
    assert s2.status_code == 200, s2.text
    det2 = client.get(f"/api/v1/creators/{cr_data['creator_id']}").json()
    assert det2["creator"]["item_count"] == 4

    # 1-click claim cold-start suggestion `MOMO`
    momo_sug = next(x for x in sug["items"] if x["name"].upper() == "MOMO")
    cl = client.post("/api/v1/creators/claim-suggestion", headers=hdrs, json={
        "name": momo_sug["name"],
        "item_ids": momo_sug["item_ids"],
        "creator_kind": "cn_selfie",
    })
    assert cl.status_code == 200, cl.text
    assert cl.json()["claimed_count"] >= 2

    # Starter smart groups should recommend `🔥 国产自拍 / 网黄`!
    rec = client.get("/api/v1/groups/recommendations").json()
    rec_keys = {g["group_key"] for g in rec["items"]}
    assert "auto-type-cn_selfie" in rec_keys


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg required for real video dedup test")
def test_03_real_ffmpeg_3mode_perceptual_dedup_and_cloud_guard(tmp_path: Path):
    """Real ffmpeg test proving:
    1) Mode 1 exact_reencode (resized 360p + corner watermark + total rename) -> winner = clean 720p original!
    2) Mode 2 intro_shifted (4s prepended ad intro + reencode) -> detected with offset ~4s!
    3) Mode 3 subclip_in_compilation (embedded at t=6s in 26s compilation) -> detected with offset ~6s!
    4) Distinct video -> ZERO false positive!
    5) Lossless merge_fold (preserves user favorite) & permanent dismiss!
    6) Cloud mount (`is_cloud_mount=True`) strictly skipped (0 ffmpeg reads)!
    """
    vid_dir = tmp_path / "real_videos"
    vids = _generate_synthetic_dedup_videos(vid_dir)

    # First verify pure algorithm directly on the 5 real MP4 files
    fp_orig = compute_video_vhash(vids["orig"])
    fp_reenc = compute_video_vhash(vids["reenc"])
    fp_intro = compute_video_vhash(vids["intro_shifted"])
    fp_comp = compute_video_vhash(vids["compilation"])
    fp_dist = compute_video_vhash(vids["distinct"])
    for fp in (fp_orig, fp_reenc, fp_intro, fp_comp, fp_dist):
        assert fp["ok"] is True

    def _to_row(fp: dict) -> dict:
        return {
            "duration_sec": fp["duration_sec"],
            "vhash_hex": fp["vhash_hex"],
            "keyframe_seq_json": json.dumps(fp["keyframe_seq"]),
        }

    m1 = compare_video_fingerprints(_to_row(fp_orig), _to_row(fp_reenc))
    assert m1 is not None and m1["match_kind"] == "exact_reencode" and m1["confidence"] >= 85.0

    m2 = compare_video_fingerprints(_to_row(fp_orig), _to_row(fp_intro))
    assert m2 is not None and m2["match_kind"] == "intro_shifted"
    assert 2.0 <= m2["offset_sec"] <= 6.0

    m3 = compare_video_fingerprints(_to_row(fp_orig), _to_row(fp_comp))
    assert m3 is not None and m3["match_kind"] == "subclip_in_compilation"
    assert 4.0 <= m3["offset_sec"] <= 8.0

    # Zero false positive against genuinely distinct video!
    m_neg = compare_video_fingerprints(_to_row(fp_orig), _to_row(fp_dist))
    assert m_neg is None

    # Now verify full API + DB + lossless merge + dismiss + cloud mount zero-read guard!
    client, hdrs = _make_app(tmp_path)

    # Mount local directory (`is_cloud_mount=False`)
    assert client.post("/api/v1/libraries", headers=hdrs, json={
        "library_key": "local-selfie",
        "name": "本地自拍库",
        "provider": "local",
        "root_path": str(vid_dir),
        "is_cloud_mount": False,
        "config": {"default_content_type": "cn_selfie"},
    }).status_code == 200
    assert client.post("/api/v1/libraries/local-selfie/scan", headers=hdrs).status_code == 200

    # Also mount a cloud directory (`is_cloud_mount=True`) with a copy of orig -> MUST BE SKIPPED!
    cloud_dir = tmp_path / "cloud_selfie"
    cloud_dir.mkdir()
    shutil.copy2(vids["orig"], cloud_dir / "网盘副本_绝不拉流.mp4")
    assert client.post("/api/v1/libraries", headers=hdrs, json={
        "library_key": "cloud-selfie",
        "name": "网盘自拍库",
        "provider": "local",
        "root_path": str(cloud_dir),
        "is_cloud_mount": True,
        "config": {"default_content_type": "cn_selfie"},
    }).status_code == 200
    assert client.post("/api/v1/libraries/cloud-selfie/scan", headers=hdrs).status_code == 200

    # Index local fingerprints via API -> 5 local indexed, 1 cloud strictly skipped!
    idx_res = client.post("/api/v1/dedup/index", headers=hdrs, json={"limit": 50}).json()
    assert idx_res["ok"] is True
    assert idx_res["indexed"] == 5
    assert idx_res["skipped_cloud"] >= 1

    # Scan duplicates via API
    scan_res = client.post("/api/v1/dedup/scan", headers=hdrs, json={}).json()
    assert scan_res["ok"] is True
    assert scan_res["new_candidates"] >= 3

    cands = client.get("/api/v1/dedup/candidates?status=open").json()["items"]
    kinds = {c["match_kind"] for c in cands}
    assert "exact_reencode" in kinds
    assert "intro_shifted" in kinds
    assert "subclip_in_compilation" in kinds

    # Find exact_reencode pair: verify recommended_keep chooses the clean 720p original over watermarked 360p!
    exact = next(c for c in cands if c["match_kind"] == "exact_reencode")
    winner_side = exact["side_a"] if exact["recommended_keep"] == "a" else exact["side_b"]
    loser_side = exact["side_b"] if exact["recommended_keep"] == "a" else exact["side_a"]
    assert "原版高清" in winner_side["file_name"]
    assert "91原创" in loser_side["file_name"]
    assert len(winner_side["preview_frames"]) >= 1

    # Mark the LOSER as favorited by user -> merge_fold MUST losslessly migrate favorite to winner!
    loser_ck = loser_side["canonical_key"]
    winner_ck = winner_side["canonical_key"]
    fav_resp = client.put(f"/api/v1/user/favorites/{loser_ck}", headers=hdrs)
    assert fav_resp.status_code == 200, fav_resp.text

    res_merge = client.post(f"/api/v1/dedup/candidates/{exact['id']}/resolve", headers=hdrs, json={
        "action": "merge_fold",
        "keep_side": exact["recommended_keep"],
    })
    assert res_merge.status_code == 200, res_merge.text
    assert res_merge.json()["status"] == "merged"

    # Winner now owns BOTH sources and inherited the user's favorite!
    w_detail = client.get(f"/api/v1/catalog/items/{winner_ck}").json()
    assert len(w_detail["sources"]) >= 2
    assert w_detail["favorite"] is True

    # Dismiss another candidate -> stays permanently suppressed across subsequent re-scans!
    other_cand = next(c for c in cands if c["id"] != exact["id"] and c["status"] == "open")
    res_dis = client.post(f"/api/v1/dedup/candidates/{other_cand['id']}/resolve", headers=hdrs, json={"action": "dismiss"})
    assert res_dis.status_code == 200, res_dis.text
    assert res_dis.json()["status"] == "dismissed"

    # Re-scan must NOT resurrect the dismissed pair!
    client.post("/api/v1/dedup/scan", headers=hdrs, json={})
    open_ids = {c["id"] for c in client.get("/api/v1/dedup/candidates?status=open").json()["items"]}
    assert other_cand["id"] not in open_ids
