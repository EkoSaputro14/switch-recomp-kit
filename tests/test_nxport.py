"""Unit & integration tests for switch-recomp-kit (`nxport`)."""

import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from nxport import DEFAULT_RUNTIME_DIR  # noqa: E402
from nxport.cli import build_parser  # noqa: E402
from nxport.doctor import analyze_log_text  # noqa: E402
from nxport.nso_inspect import lz4_block_decompress, probe_target  # noqa: E402
from nxport.scaffold import scaffold_game  # noqa: E402


class TestNxport(unittest.TestCase):
    def test_lz4_overlapping_match(self):
        # 1 literal 'A', match offset=1, len=4+1=5 -> 'AAAAAA'
        compressed = bytes([0x11, ord("A"), 0x01, 0x00])
        self.assertEqual(lz4_block_decompress(compressed, 6), b"AAAAAA")

    def test_scaffold_no_dnfduel_leakage(self):
        if not ((DEFAULT_RUNTIME_DIR / "runtime").is_dir() and (DEFAULT_RUNTIME_DIR / "CMakeLists.txt").is_file()):
            self.skipTest("upstream runtime dir missing")
        with tempfile.TemporaryDirectory() as td:
            out_repo = Path(td) / "testport-android"
            game_dir = scaffold_game(
                slug="testgame",
                title="Test Game",
                runtime_dir=DEFAULT_RUNTIME_DIR,
                output_dir=out_repo,
                engine="generic",
                title_id="0100123456780000",
                build_id="ABCDEF0123456789",
            )
            self.assertTrue((game_dir / "game.cpp").is_file())
            self.assertTrue((game_dir / "AndroidManifest.xml").is_file())
            self.assertTrue((game_dir / "import" / "testgame_import_jni.cpp").is_file())
            self.assertTrue((out_repo / ".github" / "workflows" / "build-testgame.yml").is_file())

            # Ensure no hardcoded DNF Duel identifiers leaked into games/testgame/
            for p in game_dir.rglob("*"):
                if p.is_file():
                    content = p.read_text("utf-8", "ignore")
                    self.assertNotIn("io.github.dnfduelrecomp", content, msg=str(p))
                    self.assertNotIn("DNF Duel", content, msg=str(p))
                    self.assertNotIn("dnfduel", content, msg=str(p))
                    self.assertNotIn("7E3B875A3F823346", content, msg=str(p))

            cmake_txt = (out_repo / "CMakeLists.txt").read_text("utf-8")
            self.assertIn('set(NX_GAME "testgame"', cmake_txt)
            self.assertIn("${NX_GAME}import", cmake_txt)

    def test_doctor_parser(self):
        sample = "\n".join([
            "dnfduel: main build 7E3B875A recognized and supported",
            "fs: mounted aoc0: (aoc 1) -> /sdcard/DNF Duel/aoc/1",
            "ipc: aoc:u cmd 50 not implemented (stub ok)",
            "ipc: no implementation for service 'bsd:u', using a stub",
            "nvn/vk: per frame over 60: 29.5 fps, 3.0 submits, replay 13.20 ms, submit (encode) 0.50 ms, fence wait 8.10 ms, other 0.60 ms, present 0.90 ms, upload 0.30 MB",
            "td: #0 vp 0 0 480 270 tgt 480x270",
            "fs: OpenFile(rom:/Engine/Config/BaseDLC.ini) not found",
            "fs: OpenFile(rom:/RED/Content/MissingAsset.uasset) not found",
            "audio: mix out: peak 12000, rms 400, 100 of 2000 frames silent, 0 dropped, 0 underruns, queue 4",
        ])
        report = analyze_log_text(sample, verbose=False)
        self.assertIn("7E3B875A", report)
        self.assertIn("aoc:u cmd 50", report)
        self.assertIn("Low-res scene render targets detected: 480x270", report)
        self.assertIn("MissingAsset.uasset", report)
        self.assertNotIn("BaseDLC.ini", report)

    def test_probe_dnfduel_if_available(self):
        env_bin = os.environ.get("NXPORT_TEST_MAIN_BIN")
        if not env_bin or not Path(env_bin).is_file() or not (DEFAULT_RUNTIME_DIR / "runtime").is_dir():
            self.skipTest("NXPORT_TEST_MAIN_BIN or runtime dir unavailable")
        main_bin = Path(env_bin)
        rep = probe_target(main_bin, DEFAULT_RUNTIME_DIR)
        self.assertEqual(rep.engine, "ue4")
        self.assertIn("NVN", rep.graphics_apis)
        self.assertGreater(rep.nx_imports_total, 50)

    def test_cli_unpack_update_mode(self):
        args = build_parser().parse_args(["unpack", "upd.nsp", "--out", "/tmp/out", "--mode", "update"])
        self.assertEqual(args.mode, "update")


if __name__ == "__main__":
    unittest.main()
