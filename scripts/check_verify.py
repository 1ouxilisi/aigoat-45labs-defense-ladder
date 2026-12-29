#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""verify_release.py 自检（纯标准库，Windows / Linux 通用）。

用法（仓库根目录）：
    python3 scripts/check_verify.py
    python3 scripts/check_verify.py --root .

校验（19 项）：
  1. 用 build_release.py 生成基线发布包（ZIP + 侧车 + manifest）；
  2. 文本模式校验通过：exit 0 + `VERIFIED` + 版本 / 哈希；
  3. JSON 模式校验通过：11 项 checks 全 PASS、ok / sha256 / version / tag / file_count；
  4. `--extract` 安全解压（去掉顶层目录）、逐文件哈希一致、解压后的 MCP 脚本可运行；
  5. 篡改一个文件内容（同步更新侧车）→ hashes FAIL、exit 1（证明清单逐文件哈希有效）；
  6. ZIP 多出清单外文件 → entries FAIL；
  7. 删除 docs/index.html → entries / required / hashes FAIL；
  8. 篡改 manifest.file_count → manifest FAIL（entries / hashes 仍 PASS）；
  9. 改包内 SERVER_VERSION 并同步清单哈希 → version FAIL、manifest / hashes 仍 PASS；
  10. 缺少 `.sha256` 侧车 → sidecar_format / sidecar_hash FAIL；
  11. 侧车哈希写错 → sidecar_format PASS、sidecar_hash FAIL；
  12. 侧车内文件名不符 → sidecar_format / sidecar_hash FAIL；
  13. 路径穿越条目 `../evil.txt` → path_safety FAIL；`--extract` 被拒且不写出越界文件；
  14. 符号链接条目 → path_safety FAIL；
  15. 重复 ZIP 条目 → path_safety FAIL；
  16. 截断的 ZIP → zip_integrity FAIL、exit 1，且 `--format json` 仍输出可解析 JSON；
  17. 解压目标非空 → exit 2、原文件不被改动、extracted_to=null；
  18. 缺少 RELEASE-MANIFEST.json → manifest / entries FAIL；
  19. 禁止条目（__pycache__ / *.pyc）→ forbidden FAIL。

作为 reproduce.py 第 16 项运行：全部 PASS 退出码 0，否则打印 [FAIL] 行并退出码 1。
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import warnings
import zipfile

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def run(cmd, cwd=None):
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return subprocess.run(cmd, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def write_sidecar(zip_path):
    digest = hashlib.sha256(open(zip_path, "rb").read()).hexdigest()
    with open(zip_path + ".sha256", "w", encoding="utf-8", newline="\n") as f:
        f.write("%s  %s\n" % (digest, os.path.basename(zip_path)))
    return digest


def clone_zip(src, dst, replace=None, add=None, drop=None):
    replace = replace or {}
    drop = set(drop or [])
    with zipfile.ZipFile(src) as zin, zipfile.ZipFile(dst, "w", zipfile.ZIP_DEFLATED) as zout:
        for info in zin.infolist():
            if info.filename in drop:
                continue
            data = replace[info.filename] if info.filename in replace else zin.read(info.filename)
            zi = zipfile.ZipInfo(info.filename, date_time=info.date_time)
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = info.create_system
            zi.external_attr = info.external_attr
            zout.writestr(zi, data)
        for item in (add or []):
            name, data = item[0], item[1]
            mode = item[2] if len(item) > 2 else (0o100644 << 16)
            zi = zipfile.ZipInfo(name, date_time=(2026, 12, 28, 0, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.create_system = 3
            zi.external_attr = mode
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                zout.writestr(zi, data)


def ckmap(data):
    return {c["id"]: c for c in data.get("checks", [])}


def main():
    ap = argparse.ArgumentParser(description="verify_release.py 自检")
    ap.add_argument("--root", default=None)
    args = ap.parse_args()
    root = os.path.abspath(args.root or ROOT)
    verify_py = os.path.join(root, "scripts", "verify_release.py")
    build_py = os.path.join(root, "scripts", "build_release.py")
    sys.path.insert(0, os.path.join(root, "scripts"))
    import build_release  # noqa: E402

    ok = 0
    total = 0

    def check(cond, name, detail=""):
        nonlocal ok, total
        total += 1
        if cond:
            ok += 1
            print("[PASS] " + name)
        else:
            print("[FAIL] " + name + ("：" + str(detail) if detail else ""))

    def verify_json(zip_path, *extra):
        p = run([sys.executable, verify_py, zip_path, "--format", "json", *extra])
        try:
            data = json.loads(p.stdout)
        except Exception:
            data = {"_parse_error": p.stdout[-200:], "_stderr": p.stderr[-200:]}
        return p, data

    tmp = tempfile.mkdtemp(prefix="aigoat_verify_check_")
    try:
        baseline = os.path.join(tmp, "bundle.zip")
        br = build_release.build_release(root, out=baseline)
        ver = br["version"]
        tag = br["tag"]
        prefix = br["prefix"]
        manifest_path = prefix + "/RELEASE-MANIFEST.json"
        with zipfile.ZipFile(baseline) as z:
            manifest = json.loads(z.read(manifest_path).decode("utf-8"))
        check(os.path.isfile(baseline) and os.path.isfile(baseline + ".sha256")
              and manifest.get("file_count") == br["files"] and manifest.get("version") == ver,
              "基线：build_release.py 生成 ZIP + 侧车 + manifest",
              (br["bytes"], br["files"], ver))

        # ---- 2. 文本模式 PASS
        p = run([sys.executable, verify_py, baseline])
        out = p.stdout
        check(p.returncode == 0 and "VERIFIED  bundle.zip" in out
              and ("version %s · %d files" % (ver, br["files"])) in out
              and ("sha256 " + br["sha256"]) in out,
              "文本模式：exit 0 + VERIFIED + 版本 / 文件数 / SHA256",
              (p.returncode, out[-160:], p.stderr[-120:]))

        # ---- 3. JSON 模式 PASS
        p, data = verify_json(baseline)
        checks = ckmap(data)
        check(p.returncode == 0 and data.get("ok") is True
              and data.get("sha256") == br["sha256"] and data.get("version") == ver
              and data.get("tag") == tag and data.get("file_count") == br["files"]
              and data.get("total_checks") == 11 and data.get("failed_checks") == 0
              and len(checks) == 11 and all(c["ok"] for c in checks.values())
              and data.get("errors") == [],
              "JSON 模式：11 项 checks 全 PASS，ok / sha256 / version / tag / file_count 一致",
              {k: data.get(k) for k in ("ok", "sha256", "version", "tag", "file_count",
                                        "total_checks", "failed_checks")})

        # ---- 4. 合法解压
        ext = os.path.join(tmp, "extract_ok")
        p, data = verify_json(baseline, "--extract", ext)
        ext_manifest = os.path.join(ext, "RELEASE-MANIFEST.json")
        ext_ok = p.returncode == 0 and data.get("ok") is True and data.get("extracted_to") == os.path.abspath(ext)
        bad_ext = []
        if os.path.isfile(ext_manifest) and os.path.isdir(ext):
            em = json.load(open(ext_manifest, encoding="utf-8"))
            got = 0
            for rec in em.get("files", []):
                fp = os.path.join(ext, *rec["path"].split("/"))
                if not os.path.isfile(fp) or os.path.getsize(fp) != rec["size"]:
                    bad_ext.append(rec["path"])
                    continue
                if hashlib.sha256(open(fp, "rb").read()).hexdigest() != rec["sha256"]:
                    bad_ext.append(rec["path"])
                else:
                    got += 1
            ext_ok = ext_ok and got == em.get("file_count") and not bad_ext
        else:
            ext_ok = False
        ep = run([sys.executable, os.path.join(ext, "scripts", "aigoat_mcp.py"), "--version"], ext)
        ext_ok = ext_ok and ep.returncode == 0 and ep.stdout.strip() == "aigoat-defense-ladder " + ver
        check(ext_ok, "--extract：去掉顶层目录安全解压、逐文件哈希一致、解压后的 aigoat_mcp.py 可运行",
              (p.returncode, data.get("errors"), bad_ext[:3], ep.stdout.strip()))

        # ---- 5. 内容篡改（侧车同步更新）
        t1 = os.path.join(tmp, "tampered_payload.zip")
        clone_zip(baseline, t1, replace={prefix + "/docs/index.html": b"<html>tampered</html>"})
        write_sidecar(t1)
        p, data = verify_json(t1)
        c = ckmap(data)
        check(p.returncode == 1 and data.get("ok") is False
              and c.get("hashes", {}).get("ok") is False
              and c.get("sidecar_hash", {}).get("ok") is True
              and c.get("manifest", {}).get("ok") is True
              and c.get("entries", {}).get("ok") is True,
              "篡改 docs/index.html 并同步侧车：hashes FAIL、exit 1",
              (p.returncode, {k: c.get(k, {}).get("ok") for k in ("hashes", "sidecar_hash", "manifest", "entries")}))

        # ---- 6. 多余条目
        t2 = os.path.join(tmp, "extra_entry.zip")
        clone_zip(baseline, t2, add=[(prefix + "/extra.txt", b"extra\n")])
        write_sidecar(t2)
        p, data = verify_json(t2)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("entries", {}).get("ok") is False
              and c.get("hashes", {}).get("ok") is True,
              "ZIP 多出清单外文件：entries FAIL",
              {k: c.get(k, {}).get("ok") for k in ("entries", "hashes", "required")})

        # ---- 7. 删除必需文件
        t3 = os.path.join(tmp, "missing_file.zip")
        clone_zip(baseline, t3, drop=[prefix + "/docs/index.html"])
        write_sidecar(t3)
        p, data = verify_json(t3)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("entries", {}).get("ok") is False
              and c.get("required", {}).get("ok") is False
              and c.get("hashes", {}).get("ok") is False,
              "删除 docs/index.html：entries / required / hashes FAIL",
              {k: c.get(k, {}).get("ok") for k in ("entries", "required", "hashes")})

        # ---- 8. manifest.file_count 篡改
        t4 = os.path.join(tmp, "bad_count.zip")
        m4 = json.loads(json.dumps(manifest))
        m4["file_count"] = m4["file_count"] + 1
        clone_zip(baseline, t4, replace={manifest_path: (json.dumps(m4, ensure_ascii=False, indent=2) + "\n").encode("utf-8")})
        write_sidecar(t4)
        p, data = verify_json(t4)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("manifest", {}).get("ok") is False
              and c.get("entries", {}).get("ok") is True
              and c.get("hashes", {}).get("ok") is True,
              "篡改 manifest.file_count：manifest FAIL，entries / hashes 仍 PASS",
              {k: c.get(k, {}).get("ok") for k in ("manifest", "entries", "hashes")})

        # ---- 9. 版本不一致（源文件与 manifest 记录同步改，其余哈希仍成立）
        t5 = os.path.join(tmp, "bad_version.zip")
        m5 = json.loads(json.dumps(manifest))
        with zipfile.ZipFile(baseline) as z:
            src = z.read(prefix + "/scripts/aigoat_mcp.py").decode("utf-8")
        old_line = 'SERVER_VERSION = "%s"' % ver
        if old_line not in src:
            check(False, "改包内 SERVER_VERSION 并同步清单哈希：version FAIL、manifest / hashes 仍 PASS",
                  "基线里找不到 " + old_line)
        else:
            new_src = src.replace(old_line, 'SERVER_VERSION = "9.9.9"', 1).encode("utf-8")
            for rec in m5["files"]:
                if rec["path"] == "scripts/aigoat_mcp.py":
                    rec["size"] = len(new_src)
                    rec["sha256"] = sha256_bytes(new_src)
            m5b = (json.dumps(m5, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
            clone_zip(baseline, t5, replace={prefix + "/scripts/aigoat_mcp.py": new_src, manifest_path: m5b})
            write_sidecar(t5)
            p, data = verify_json(t5)
            c = ckmap(data)
            check(p.returncode == 1 and data.get("ok") is False
                  and c.get("version", {}).get("ok") is False
                  and c.get("manifest", {}).get("ok") is True
                  and c.get("hashes", {}).get("ok") is True
                  and c.get("required", {}).get("ok") is True,
                  "改包内 SERVER_VERSION 并同步清单哈希：version FAIL、manifest / hashes 仍 PASS",
                  {k: c.get(k, {}).get("ok") for k in ("version", "manifest", "hashes", "required")})

        # ---- 10. 缺侧车
        t6 = os.path.join(tmp, "nosidecar.zip")
        shutil.copyfile(baseline, t6)
        p, data = verify_json(t6)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("sidecar_format", {}).get("ok") is False
              and c.get("sidecar_hash", {}).get("ok") is False
              and c.get("zip_integrity", {}).get("ok") is True,
              "缺少 .sha256 侧车：sidecar_format / sidecar_hash FAIL",
              (p.returncode, {k: c.get(k, {}).get("ok") for k in ("sidecar_format", "sidecar_hash", "zip_integrity")}))

        # ---- 11. 侧车哈希写错
        t7 = os.path.join(tmp, "badhash.zip")
        shutil.copyfile(baseline, t7)
        with open(t7 + ".sha256", "w", encoding="utf-8", newline="\n") as f:
            f.write("%s  %s\n" % ("0" * 64, os.path.basename(t7)))
        p, data = verify_json(t7)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("sidecar_format", {}).get("ok") is True
              and c.get("sidecar_hash", {}).get("ok") is False,
              "侧车哈希写错：sidecar_format PASS、sidecar_hash FAIL",
              {k: c.get(k, {}).get("ok") for k in ("sidecar_format", "sidecar_hash")})

        # ---- 12. 侧车文件名不符
        t8 = os.path.join(tmp, "badname.zip")
        shutil.copyfile(baseline, t8)
        digest = hashlib.sha256(open(t8, "rb").read()).hexdigest()
        with open(t8 + ".sha256", "w", encoding="utf-8", newline="\n") as f:
            f.write("%s  other-name.zip\n" % digest)
        p, data = verify_json(t8)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("sidecar_format", {}).get("ok") is False
              and c.get("sidecar_hash", {}).get("ok") is False,
              "侧车内文件名不符：sidecar_format / sidecar_hash FAIL",
              {k: c.get(k, {}).get("ok") for k in ("sidecar_format", "sidecar_hash")})

        # ---- 13. 路径穿越 + 拒绝解压
        t9 = os.path.join(tmp, "traversal.zip")
        clone_zip(baseline, t9, add=[(prefix + "/../evil.txt", b"evil\n")])
        write_sidecar(t9)
        p, data = verify_json(t9)
        c = ckmap(data)
        ext_bad = os.path.join(tmp, "evil_out")
        p2, data2 = verify_json(t9, "--extract", ext_bad)
        escaped = os.path.exists(os.path.join(tmp, "evil.txt"))
        check(p.returncode == 1 and c.get("path_safety", {}).get("ok") is False
              and p2.returncode == 1 and data2.get("extracted_to") is None
              and not escaped and not os.path.exists(ext_bad),
              "路径穿越条目 ../evil.txt：path_safety FAIL，--extract 被拒且无越界写出",
              (p.returncode, c.get("path_safety", {}).get("ok"), p2.returncode, escaped, os.path.exists(ext_bad)))

        # ---- 14. 符号链接条目
        t10 = os.path.join(tmp, "symlink.zip")
        clone_zip(baseline, t10, add=[(prefix + "/link", b"../../etc/passwd", 0o120777 << 16)])
        write_sidecar(t10)
        p, data = verify_json(t10)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("path_safety", {}).get("ok") is False,
              "符号链接条目：path_safety FAIL", c.get("path_safety"))

        # ---- 15. 重复条目
        t11 = os.path.join(tmp, "duplicate.zip")
        clone_zip(baseline, t11, add=[(prefix + "/dup.txt", b"one"), (prefix + "/dup.txt", b"two")])
        write_sidecar(t11)
        p, data = verify_json(t11)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("path_safety", {}).get("ok") is False,
              "重复 ZIP 条目：path_safety FAIL", c.get("path_safety"))

        # ---- 16. 截断 ZIP，JSON 仍可解析
        t12 = os.path.join(tmp, "broken.zip")
        zbytes = open(baseline, "rb").read()
        with open(t12, "wb") as f:
            f.write(zbytes[:max(200, len(zbytes) // 3)])
        write_sidecar(t12)
        p, data = verify_json(t12)
        c = ckmap(data)
        check(p.returncode == 1 and data.get("ok") is False
              and c.get("zip_integrity", {}).get("ok") is False
              and data.get("total_checks") == 11 and data.get("failed_checks", 0) >= 1,
              "截断 ZIP：zip_integrity FAIL、exit 1，--format json 仍输出可解析 JSON",
              (p.returncode, data.get("total_checks"), data.get("failed_checks"), data.get("_parse_error")))

        # ---- 17. 解压目标非空被拒
        ne = os.path.join(tmp, "nonempty")
        os.makedirs(ne)
        sentinel = os.path.join(ne, "keep.txt")
        with open(sentinel, "w", encoding="utf-8") as f:
            f.write("keep")
        p, data = verify_json(baseline, "--extract", ne)
        check(p.returncode == 2 and data.get("ok") is False
              and data.get("extracted_to") is None
              and open(sentinel, encoding="utf-8").read() == "keep"
              and any("非空" in e for e in data.get("errors", []))
              and all(c["ok"] for c in data.get("checks", [])),
              "解压目标非空：exit 2、原文件不动、extracted_to=null",
              (p.returncode, data.get("errors"), data.get("extracted_to")))

        # ---- 18. 缺 manifest
        t13 = os.path.join(tmp, "no_manifest.zip")
        clone_zip(baseline, t13, drop=[manifest_path])
        write_sidecar(t13)
        p, data = verify_json(t13)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("manifest", {}).get("ok") is False
              and c.get("entries", {}).get("ok") is False,
              "缺少 RELEASE-MANIFEST.json：manifest / entries FAIL",
              {k: c.get(k, {}).get("ok") for k in ("manifest", "entries")})

        # ---- 19. 禁止条目
        t14 = os.path.join(tmp, "forbidden.zip")
        clone_zip(baseline, t14, add=[(prefix + "/scripts/__pycache__/x.pyc", b"\x00\x00")])
        write_sidecar(t14)
        p, data = verify_json(t14)
        c = ckmap(data)
        check(p.returncode == 1 and c.get("forbidden", {}).get("ok") is False,
              "禁止条目 __pycache__ / *.pyc：forbidden FAIL", c.get("forbidden"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("结果：%d/%d verify checks passed" % (ok, total))
    return 0 if ok == total else 1


if __name__ == "__main__":
    sys.exit(main())