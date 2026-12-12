import hashlib
import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CANDIDATE = (ROOT / ".github/workflows/candidate-build.yml").read_text()
QEMU = (ROOT / ".github/workflows/qemu-validate.yml").read_text()


class QemuWorkflowTests(unittest.TestCase):
    @staticmethod
    def continue_chain_script() -> str:
        block = QEMU[QEMU.index("      - name: Dispatch validated publish\n") :]
        run = block[block.index("        run: |\n") + len("        run: |\n") :]
        return textwrap.dedent(run)

    def test_candidate_exports_build_decision_and_dispatches_only_new_candidates(self) -> None:
        self.assertIn(
            "build_required: ${{ steps.decide.outputs.build_required }}", CANDIDATE
        )
        self.assertIn(
            "Force a rebuild but do not overwrite an existing formal release",
            CANDIDATE,
        )
        handoff = CANDIDATE[CANDIDATE.index("  continue-chain:\n") :]
        self.assertIn("needs: package", handoff)
        self.assertIn("needs.package.result == 'success'", handoff)
        self.assertIn("github.ref == 'refs/heads/main'", handoff)
        self.assertIn("actions: write", handoff)
        self.assertIn("timeout-minutes: 5", handoff)
        self.assertIn("gh workflow run qemu-validate.yml", handoff)
        self.assertIn('-f candidate_run_id="$GITHUB_RUN_ID"', handoff)

    def test_candidate_packages_after_all_parallel_builds_succeed(self) -> None:
        prepare, jobs = CANDIDATE.split("\n  compile:\n", 1)
        compile_job, jobs = jobs.split("\n  package:\n", 1)
        package = jobs.split("\n  continue-chain:\n", 1)[0]

        self.assertIn("needs: prepare", compile_job)
        self.assertIn("if: needs.prepare.outputs.build_required == 'true'", compile_job)
        self.assertIn("part: [cli, app-server, ripgrep]", compile_job)
        self.assertIn("fail-fast: false", compile_job)
        self.assertIn("measure_build_memory.sh", compile_job)
        self.assertIn('"${RUNNER_TEMP}/candidate-inputs/bwrap"', compile_job)
        self.assertIn("name: codex-riscv64-binaries-${{ matrix.part }}", compile_job)
        self.assertIn("overwrite: true", prepare)
        self.assertIn("overwrite: true", compile_job)

        self.assertIn("needs: [prepare, compile]", package)
        self.assertIn("pattern: codex-riscv64-binaries-*", package)
        self.assertIn('--prebuilt-dir "${RUNNER_TEMP}/candidate-inputs"', package)
        self.assertLess(
            package.index("actions/attest@"),
            package.index("name: codex-riscv64-candidate"),
        )
        self.assertNotIn("overwrite: true", package)

    def test_candidate_shares_v8_source_and_musl_libraries(self) -> None:
        prepare, jobs = CANDIDATE.split("\n  compile:\n", 1)
        self.assertLess(
            prepare.index("workflow/scripts/prepare_cargo_v8.py"),
            prepare.index("cargo metadata"),
        )
        self.assertIn("cargo-home/config.toml cargo-home/cargo-v8", prepare)
        self.assertIn(
            '"codex-musl-tools-${TARGET}"/{openssl-*,libcap-*}/prefix', prepare
        )
        self.assertNotIn('>"$cargo_home/config.toml"', prepare)
        compile_job = jobs.split("\n  package:\n", 1)[0]
        self.assertLess(
            compile_job.index("&extract-build-inputs"),
            compile_job.index("run: *setup-musl"),
        )

    def test_candidate_binary_groups_use_shared_inputs(self) -> None:
        script = ROOT / "scripts/compile_candidate.sh"
        stub = """
            source "$1"
            expected_v8="$PWD/v8/librusty_v8_ptrcomp_sandbox_release_${candidate_target}.a.gz"
            build_candidate_binaries() {
                test "$RUSTY_V8_ARCHIVE" = "$expected_v8"
                mkdir -p "$1"
                echo -n "$CODEX_BWRAP_SHA256" > "$1/$2"
            }
            STRIP=true compile_candidate "$2" source "$2" bwrap v8
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "source/codex-rs").mkdir(parents=True)
            (root / "v8").mkdir()
            (root / "bwrap").write_bytes(b"bwrap")
            digest = hashlib.sha256(b"bwrap").hexdigest()
            for part, binaries in {
                "cli": ["codex"],
                "app-server": [
                    "codex-app-server",
                    "codex-exec-server",
                    "codex-code-mode-host",
                    "codex-responses-api-proxy",
                ],
            }.items():
                subprocess.run(
                    ["bash", "-eu", "-c", stub, "bash", str(script), part],
                    cwd=root,
                    check=True,
                )
                self.assertEqual(
                    {p.name: p.read_text() for p in (root / part).iterdir()},
                    dict.fromkeys(binaries, digest),
                )

    def test_compiler_cache_is_scoped_and_never_skips_builds(self) -> None:
        job = CANDIDATE.split("\n  compile:\n", 1)[1].split("\n  package:\n", 1)[0]
        setup, cache = job.split("      - name: 恢复 Rust 编译缓存", 1)
        self.assertIn("if: matrix.part != 'ripgrep'", setup)
        self.assertLess(setup.index("sha256sum -c -"), setup.index("RUSTC_WRAPPER="))
        self.assertIn("SCCACHE_IDLE_TIMEOUT=0", setup)
        self.assertIn("$version-$TARGET-$RUST-$ZIG-$PART-", setup)
        restore, rest = cache.split("      - name: 构建 ${{ matrix.part }}", 1)
        self.assertIn("path: ${{ runner.temp }}/rust-cache", restore)
        self.assertIn("needs.prepare.outputs.lock_digest", restore)
        self.assertIn("restore-keys: ${{ steps.sccache.outputs.prefix }}", restore)
        build, save = rest.split("      - name: 保存 Rust 编译缓存", 1)
        self.assertNotIn("cache-hit", build)
        self.assertIn("compile_candidate.sh", build)
        self.assertIn("github.event_name == 'workflow_dispatch'", save)
        self.assertIn("steps.rust_cache.outputs.cache-hit != 'true'", save)
        self.assertIn("key: ${{ steps.rust_cache.outputs.cache-primary-key }}", save)

    def test_qemu_validation_is_explicitly_dispatched_and_publishes_after_success(self) -> None:
        self.assertIn("workflow_dispatch:", QEMU)
        self.assertNotIn("workflow_run:", QEMU)
        self.assertIn("candidate_run_id:", QEMU)
        self.assertIn("group: qemu-${{ inputs.candidate_run_id }}", QEMU)
        self.assertIn("cancel-in-progress: false", QEMU)
        self.assertIn("if: github.ref == 'refs/heads/main'", QEMU)
        self.assertIn("timeout-minutes: 150", QEMU)
        validation = QEMU.split("\n  continue-chain:\n", 1)[0]
        self.assertIn("runs-on: ubuntu-26.04", validation)
        self.assertIn("qemu-system-riscv qemu-utils qemu-efi-riscv64", validation)
        validate = QEMU[: QEMU.index("  continue-chain:\n")]
        self.assertIn("actions: read", validate)
        self.assertNotIn("actions: write", validate)
        self.assertIn("attestations: read", QEMU)
        self.assertIn(
            "actions/cache@55cc8345863c7cc4c66a329aec7e433d2d1c52a9", QEMU
        )
        self.assertIn("path: .work/qemu", QEMU)
        self.assertIn("id: qemu_image", QEMU)
        self.assertIn("steps.qemu_image.outputs.sha256", QEMU)
        self.assertIn("workflow_handoff.py wait-candidate", QEMU)
        self.assertIn('--run-id "$CANDIDATE_RUN_ID"', QEMU)
        self.assertIn("--target qemu", QEMU)
        self.assertIn(
            '--output "$RUNNER_TEMP/qemu-validation/qemu-report.json"', QEMU
        )
        attempt = QEMU.index("id: validation_attempt")
        self.assertIn(
            'validation_attempt: ${{ steps.validation_attempt.outputs.attempt }}',
            validate,
        )
        self.assertLess(attempt, QEMU.index("name: Write validation summary"))
        self.assertLess(attempt, QEMU.index("name: Upload QEMU report and logs"))
        self.assertIn("if: always()", QEMU)
        self.assertIn(
            "qemu-validation-${{ github.run_id }}-${{ steps.validation_attempt.outputs.attempt }}",
            QEMU,
        )
        publish = QEMU[QEMU.index("  continue-chain:\n") :]
        self.assertIn("needs.validate.result == 'success'", publish)
        self.assertIn("timeout-minutes: 5", publish)
        self.assertIn(
            'ORIGINAL_VALIDATION_ATTEMPT: ${{ needs.validate.outputs.validation_attempt }}',
            publish,
        )
        self.assertIn("gh workflow run publish.yml", publish)
        rerun_guard = 'if [[ "$ORIGINAL_VALIDATION_ATTEMPT" != "$GITHUB_RUN_ATTEMPT" ]]'
        self.assertIn(rerun_guard, publish)
        qemu_dispatch = publish.index("gh workflow run qemu-validate.yml")
        publish_dispatch = publish.index("gh workflow run publish.yml")
        self.assertLess(qemu_dispatch, publish_dispatch)
        self.assertIn('candidate_run_id="$CANDIDATE_RUN_ID"', publish)
        self.assertIn("exit 0", publish)
        self.assertIn('CANDIDATE_RUN_ID: ${{ inputs.candidate_run_id }}', publish)
        self.assertIn('candidate_run_id="$CANDIDATE_RUN_ID"', publish)
        self.assertIn('validation_run_id="$GITHUB_RUN_ID"', publish)
        self.assertIn('validation_run_attempt="$ORIGINAL_VALIDATION_ATTEMPT"', publish)

    def run_continue_chain(
        self, *, current_attempt: str, original_attempt: str, gh_exit: str = "0"
    ) -> tuple[subprocess.CompletedProcess[str], str, str]:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            args_path = root / "gh-args"
            fake_gh = bin_dir / "gh"
            fake_gh.write_text(
                "#!/usr/bin/env bash\n"
                "printf '%s\\n' \"$@\" > \"$GH_ARGS_PATH\"\n"
                "exit \"${GH_EXIT:-0}\"\n"
            )
            fake_gh.chmod(0o755)
            summary_path = root / "summary"
            environment = {
                **os.environ,
                "PATH": f"{bin_dir}:{os.environ['PATH']}",
                "GH_ARGS_PATH": str(args_path),
                "GH_EXIT": gh_exit,
                "GITHUB_STEP_SUMMARY": str(summary_path),
                "GITHUB_RUN_ATTEMPT": current_attempt,
                "ORIGINAL_VALIDATION_ATTEMPT": original_attempt,
                "CANDIDATE_RUN_ID": "42",
                "GITHUB_REPOSITORY": "example/repository",
                "GITHUB_RUN_ID": "100",
            }
            result = subprocess.run(
                ["bash", "-e"],
                input=self.continue_chain_script(),
                text=True,
                capture_output=True,
                env=environment,
                check=False,
            )
            args = args_path.read_text() if args_path.exists() else ""
            summary = summary_path.read_text() if summary_path.exists() else ""
            return result, args, summary

    def test_same_attempt_dispatches_publish_with_matching_validation_attempt(self) -> None:
        result, args, _summary = self.run_continue_chain(
            current_attempt="2", original_attempt="2"
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("publish.yml", args)
        self.assertNotIn("qemu-validate.yml", args)
        self.assertIn("validation_run_attempt=2", args)

    def test_rerun_dispatches_fresh_qemu_validation_and_exits_successfully(self) -> None:
        result, args, summary = self.run_continue_chain(
            current_attempt="3", original_attempt="2"
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("qemu-validate.yml", args)
        self.assertNotIn("publish.yml", args)
        self.assertIn("Re-dispatching QEMU validation", summary)

    def test_failed_rerun_qemu_dispatch_is_not_hidden_by_exit_zero(self) -> None:
        result, _args, _summary = self.run_continue_chain(
            current_attempt="3", original_attempt="2", gh_exit="7"
        )
        self.assertEqual(result.returncode, 7)
