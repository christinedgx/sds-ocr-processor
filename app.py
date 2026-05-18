import io
import os
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Optional

import streamlit as st

st.set_page_config(layout="centered", page_title="SDS OCR Processor")

OCRMYPDF_EXIT_SUCCESS = 0
OCRMYPDF_EXIT_WARNING = 1
OCRMYPDF_EXIT_ALREADY_TEXT = 6

TARGET_SIZE_BYTES = 2 * 1024 * 1024
COMPRESSION_PRESETS = ("/ebook", "/screen")

STATUS_SUCCESS = "success"
STATUS_WARNING = "warning"
STATUS_SKIPPED = "skipped"
STATUS_FAILED = "failed"

STATUS_ICONS = {
    STATUS_SUCCESS: "✓",
    STATUS_WARNING: "⚠",
    STATUS_SKIPPED: "✓",
    STATUS_FAILED: "✗",
}


@dataclass
class FileResult:
    name: str
    status: str
    message: str = ""
    stderr: str = ""
    output_path: Optional[Path] = None
    output_bytes: Optional[bytes] = field(default=None, repr=False)
    original_size: Optional[int] = None
    final_size: Optional[int] = None


def format_size(num_bytes: int) -> str:
    mb = num_bytes / (1024 * 1024)
    return f"{mb:.2f} MB"


@lru_cache(maxsize=1)
def find_ocrmypdf() -> Optional[str]:
    on_path = shutil.which("ocrmypdf")
    if on_path:
        return on_path
    py_dir = Path(sys.executable).parent
    for candidate in (
        py_dir / "Scripts" / "ocrmypdf.exe",
        py_dir / "Scripts" / "ocrmypdf",
        py_dir / "ocrmypdf.exe",
        py_dir / "ocrmypdf",
        py_dir / "bin" / "ocrmypdf",
    ):
        if candidate.exists():
            return str(candidate)
    return None


@lru_cache(maxsize=1)
def find_ghostscript() -> Optional[str]:
    for name in ("gswin64c", "gswin32c", "gs"):
        found = shutil.which(name)
        if found:
            return found
    py_dir = Path(sys.executable).parent
    for candidate in (
        py_dir / "Library" / "bin" / "gswin64c.exe",
        py_dir / "Library" / "bin" / "gswin32c.exe",
        py_dir / "bin" / "gs",
    ):
        if candidate.exists():
            return str(candidate)
    return None


def compress_pdf(input_path: Path, output_path: Path, preset: str) -> bool:
    gs = find_ghostscript()
    if not gs:
        return False
    try:
        result = subprocess.run(
            [
                gs,
                "-sDEVICE=pdfwrite",
                "-dCompatibilityLevel=1.4",
                f"-dPDFSETTINGS={preset}",
                "-dNOPAUSE",
                "-dQUIET",
                "-dBATCH",
                f"-sOutputFile={output_path}",
                str(input_path),
            ],
            capture_output=True,
            text=True,
            timeout=300,
            env=build_subprocess_env(),
        )
        return result.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False


def compress_to_target(source_path: Path, work_dir: Path, target_bytes: int) -> tuple[Path, bool]:
    """Returns (best_path, met_target). best_path is the smallest version produced
    (which may be the original if compression failed or wasn't beneficial)."""
    best_path = source_path
    best_size = source_path.stat().st_size
    if best_size <= target_bytes:
        return best_path, True

    for idx, preset in enumerate(COMPRESSION_PRESETS):
        candidate = work_dir / f"{source_path.stem}.compressed_{idx}{source_path.suffix}"
        if not compress_pdf(source_path, candidate, preset):
            continue
        candidate_size = candidate.stat().st_size
        if candidate_size < best_size:
            best_path = candidate
            best_size = candidate_size
        if candidate_size <= target_bytes:
            return candidate, True

    return best_path, best_size <= target_bytes


@lru_cache(maxsize=1)
def build_subprocess_env() -> dict:
    """Augment PATH so child processes can find tesseract, ghostscript, etc.
    that live alongside the active Python (conda env layout)."""
    env = os.environ.copy()
    py_dir = Path(sys.executable).parent
    extra_dirs = [
        py_dir,
        py_dir / "Scripts",
        py_dir / "Library" / "bin",
        py_dir / "Library" / "usr" / "bin",
        py_dir / "Library" / "mingw-w64" / "bin",
        py_dir / "bin",
    ]
    prefix = os.pathsep.join(str(p) for p in extra_dirs if p.exists())
    if prefix:
        env["PATH"] = prefix + os.pathsep + env.get("PATH", "")

    tessdata = py_dir / "share" / "tessdata"
    if tessdata.exists() and "TESSDATA_PREFIX" not in env:
        env["TESSDATA_PREFIX"] = str(tessdata)

    return env


def get_ocrmypdf_version() -> Optional[str]:
    binary = find_ocrmypdf()
    if not binary:
        return None
    try:
        result = subprocess.run(
            [binary, "--version"],
            capture_output=True,
            text=True,
            timeout=10,
            env=build_subprocess_env(),
        )
        if result.returncode == 0:
            return result.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    return None


def ensure_session_dirs() -> tuple[Path, Path]:
    if "session_root" not in st.session_state:
        st.session_state.session_root = Path(tempfile.mkdtemp(prefix="sds_ocr_"))
    root = st.session_state.session_root
    input_dir = root / "input"
    output_dir = root / "output"
    input_dir.mkdir(exist_ok=True)
    output_dir.mkdir(exist_ok=True)
    return input_dir, output_dir


def cleanup_session_dirs() -> None:
    root = st.session_state.get("session_root")
    if root and Path(root).exists():
        shutil.rmtree(root, ignore_errors=True)
    st.session_state.pop("session_root", None)


def run_ocrmypdf(input_path: Path, output_path: Path) -> tuple[int, str]:
    binary = find_ocrmypdf()
    if not binary:
        return -1, "ocrmypdf executable not found."
    try:
        result = subprocess.run(
            [
                binary,
                "--skip-text",
                "--optimize", "1",
                "--output-type", "pdf",
                str(input_path),
                str(output_path),
            ],
            capture_output=True,
            text=True,
            timeout=600,
            env=build_subprocess_env(),
        )
        return result.returncode, result.stderr or ""
    except subprocess.TimeoutExpired:
        return -1, "Processing timed out after 600 seconds."
    except FileNotFoundError:
        return -1, "ocrmypdf executable not found on PATH."


def classify_result(exit_code: int, stderr: str) -> tuple[str, str]:
    if exit_code == OCRMYPDF_EXIT_SUCCESS:
        return STATUS_SUCCESS, "OCR completed successfully."
    if exit_code == OCRMYPDF_EXIT_WARNING:
        return STATUS_WARNING, "Completed with warnings — review output."
    if exit_code == OCRMYPDF_EXIT_ALREADY_TEXT:
        return STATUS_SKIPPED, "Already contains text — passed through."
    return STATUS_FAILED, f"ocrmypdf exited with code {exit_code}."


def build_zip(results: list[FileResult]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for r in results:
            if r.output_bytes is not None:
                zf.writestr(r.name, r.output_bytes)
    buffer.seek(0)
    return buffer.read()


def render_sidebar(ocrmypdf_version: Optional[str]) -> None:
    with st.sidebar:
        st.subheader("About")
        if ocrmypdf_version:
            st.caption(f"ocrmypdf: `{ocrmypdf_version}`")
        else:
            st.caption("ocrmypdf: not detected")

        st.subheader("Instructions")
        st.markdown(
            "1. Upload one or more scanned PDF files.\n"
            "2. Click **Process Files** to run OCR.\n"
            "3. Download individual files or the full ZIP.\n\n"
            "Files already containing text are passed through unchanged."
        )


def render_install_help() -> None:
    st.error("**ocrmypdf is not installed or not on PATH.**")
    st.markdown(
        "Install it before using this app:\n\n"
        "**macOS (Homebrew):**\n"
        "```bash\n"
        "brew install ocrmypdf tesseract ghostscript\n"
        "```\n\n"
        "**Ubuntu / Debian:**\n"
        "```bash\n"
        "sudo apt-get install ocrmypdf tesseract-ocr ghostscript\n"
        "```\n\n"
        "**Windows:** install Tesseract and Ghostscript, then `pip install ocrmypdf`. "
        "See the README for download links."
    )
    py_dir = Path(sys.executable).parent
    searched = [
        shutil.which("ocrmypdf") or "(not on PATH)",
        str(py_dir / "Scripts" / "ocrmypdf.exe"),
        str(py_dir / "Scripts" / "ocrmypdf"),
        str(py_dir / "ocrmypdf.exe"),
        str(py_dir / "ocrmypdf"),
        str(py_dir / "bin" / "ocrmypdf"),
    ]
    with st.expander("Diagnostic info"):
        st.code(
            f"sys.executable: {sys.executable}\n"
            f"PATH entries: {len(os.environ.get('PATH', '').split(os.pathsep))}\n\n"
            "Locations checked:\n" + "\n".join(f"  - {s}" for s in searched),
            language="text",
        )


def process_files(uploaded_files, status_container) -> list[FileResult]:
    input_dir, output_dir = ensure_session_dirs()

    for existing in list(input_dir.iterdir()) + list(output_dir.iterdir()):
        try:
            existing.unlink()
        except OSError:
            pass

    results: list[FileResult] = []
    progress = st.progress(0.0, text="Starting…")
    total = len(uploaded_files)
    status_lines: list[str] = []

    use_status = hasattr(st, "status")
    log_ctx = st.status("Processing files…", expanded=True) if use_status else st.expander("Processing log", expanded=True)

    with log_ctx as log:
        for idx, uploaded in enumerate(uploaded_files, start=1):
            safe_name = Path(uploaded.name).name
            input_path = input_dir / safe_name
            output_path = output_dir / safe_name

            try:
                input_path.write_bytes(uploaded.getbuffer())
            except OSError as e:
                result = FileResult(name=safe_name, status=STATUS_FAILED, message="Could not save upload.", stderr=str(e))
                results.append(result)
                line = f"{STATUS_ICONS[STATUS_FAILED]} **{safe_name}** — {result.message}"
                status_lines.append(line)
                if use_status:
                    log.write(line)
                else:
                    log.markdown(line)
                progress.progress(idx / total, text=f"{idx}/{total}: {safe_name}")
                continue

            progress.progress((idx - 0.5) / total, text=f"OCR {idx}/{total}: {safe_name}")
            exit_code, stderr = run_ocrmypdf(input_path, output_path)
            status, message = classify_result(exit_code, stderr)

            output_bytes: Optional[bytes] = None
            original_size: Optional[int] = None
            final_size: Optional[int] = None
            if status in (STATUS_SUCCESS, STATUS_WARNING, STATUS_SKIPPED):
                final_path: Optional[Path] = None
                if output_path.exists():
                    final_path = output_path
                elif status == STATUS_SKIPPED:
                    final_path = input_path

                if final_path is None:
                    status = STATUS_FAILED
                    message = "ocrmypdf reported success but no output file was produced."
                else:
                    original_size = final_path.stat().st_size
                    if original_size > TARGET_SIZE_BYTES:
                        compressed_path, met_target = compress_to_target(
                            final_path, output_dir, TARGET_SIZE_BYTES
                        )
                        final_path = compressed_path
                        final_size = final_path.stat().st_size
                        if met_target:
                            message = (
                                f"{message} Compressed "
                                f"{format_size(original_size)} → {format_size(final_size)}."
                            )
                        else:
                            if status == STATUS_SUCCESS:
                                status = STATUS_WARNING
                            message = (
                                f"{message} Could not get under 2 MB "
                                f"({format_size(original_size)} → {format_size(final_size)})."
                            )
                    else:
                        final_size = original_size
                    output_bytes = final_path.read_bytes()

            result = FileResult(
                name=safe_name,
                status=status,
                message=message,
                stderr=stderr,
                output_path=output_path if output_path.exists() else None,
                output_bytes=output_bytes,
                original_size=original_size,
                final_size=final_size,
            )
            results.append(result)

            line = f"{STATUS_ICONS[status]} **{safe_name}** — {message}"
            status_lines.append(line)
            if use_status:
                log.write(line)
            else:
                log.markdown(line)

            progress.progress(idx / total, text=f"{idx}/{total} processed")

        if use_status:
            log.update(label=f"Processed {total} file(s)", state="complete")

    progress.empty()
    return results


def render_results(results: list[FileResult]) -> None:
    st.subheader("Results")

    counts = {
        STATUS_SUCCESS: 0,
        STATUS_WARNING: 0,
        STATUS_SKIPPED: 0,
        STATUS_FAILED: 0,
    }
    for r in results:
        counts[r.status] = counts.get(r.status, 0) + 1

    processed = counts[STATUS_SUCCESS] + counts[STATUS_SKIPPED] + counts[STATUS_WARNING]
    col1, col2, col3 = st.columns(3)
    col1.metric("Processed", processed)
    col2.metric("Warnings", counts[STATUS_WARNING])
    col3.metric("Failed", counts[STATUS_FAILED])

    if counts[STATUS_WARNING]:
        st.warning(f"{counts[STATUS_WARNING]} file(s) finished with low-confidence or other OCR warnings. Review before relying on the text layer.")

    downloadable = [r for r in results if r.output_bytes is not None]
    if downloadable:
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        zip_bytes = build_zip(downloadable)
        st.download_button(
            label=f"Download ZIP ({len(downloadable)} file(s))",
            data=zip_bytes,
            file_name=f"ocr_processed_{timestamp}.zip",
            mime="application/zip",
            type="primary",
        )

        with st.expander("Individual file downloads"):
            for r in downloadable:
                cols = st.columns([3, 2, 2])
                cols[0].markdown(f"{STATUS_ICONS[r.status]} {r.name}")
                size_label = format_size(r.final_size) if r.final_size is not None else ""
                cols[1].markdown(size_label)
                cols[2].download_button(
                    label="Download",
                    data=r.output_bytes,
                    file_name=r.name,
                    mime="application/pdf",
                    key=f"dl_{r.name}",
                )

    failures = [r for r in results if r.status == STATUS_FAILED]
    if failures:
        st.subheader("Failures")
        for r in failures:
            with st.expander(f"✗ {r.name} — {r.message}"):
                st.code(r.stderr or "(no error output)", language="text")


def main() -> None:
    st.title("SDS OCR Processor")
    st.caption("Convert scanned SDS PDFs to searchable text")

    ocrmypdf_version = get_ocrmypdf_version()
    render_sidebar(ocrmypdf_version)

    if not ocrmypdf_version:
        render_install_help()
        return

    if "uploader_key" not in st.session_state:
        st.session_state.uploader_key = 0

    uploaded_files = st.file_uploader(
        "Upload PDF files",
        type=["pdf"],
        accept_multiple_files=True,
        help="Drag and drop one or more scanned PDF files.",
        key=f"uploader_{st.session_state.uploader_key}",
    )

    has_state = bool(uploaded_files) or "results" in st.session_state
    col_process, col_clear = st.columns([1, 1])
    process_clicked = col_process.button(
        "Process Files",
        type="primary",
        disabled=not uploaded_files,
        use_container_width=True,
    )
    clear_clicked = col_clear.button(
        "Clear",
        disabled=not has_state,
        use_container_width=True,
    )

    if clear_clicked:
        st.session_state.uploader_key += 1
        st.session_state.pop("results", None)
        st.rerun()

    if process_clicked and uploaded_files:
        st.session_state.pop("results", None)
        results = process_files(uploaded_files, st.empty())
        st.session_state["results"] = results

    if "results" in st.session_state:
        render_results(st.session_state["results"])


if __name__ == "__main__":
    main()
