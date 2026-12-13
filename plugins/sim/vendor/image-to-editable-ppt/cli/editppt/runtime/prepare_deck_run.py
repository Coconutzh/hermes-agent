#!/usr/bin/env python3
import argparse
from pathlib import Path

from PIL import Image

from deck_run_state import now_iso, read_json, rel_to_run, save_deck, set_run_status, sha256_file, write_json
from deck_run_state import DEFAULT_MAX_CONCURRENT_PAGES, active_pages, load_jobs, page_jobs_lock, save_jobs, update_jobs_run_status
from page_execution_state import reusable_result
from _input_normalization import normalize_inputs


WIDE_SLIDE = {"width": 13.333, "height": 7.5, "size_mode": "wide"}
PX_PER_INCH = 96
ASPECT_16_9 = 16 / 9
ASPECT_TOLERANCE = 0.03


def source_size(path):
    with Image.open(path) as image:
        return image.size


def is_close_to_wide(width_px, height_px):
    if not width_px or not height_px:
        return False
    return abs((width_px / height_px) / ASPECT_16_9 - 1) <= ASPECT_TOLERANCE


def source_size_slide(width_px, height_px):
    return {
        "width": width_px / PX_PER_INCH,
        "height": height_px / PX_PER_INCH,
        "size_mode": "source",
        "px_per_inch": PX_PER_INCH,
    }


def slide_for_source(width_px, height_px):
    if is_close_to_wide(width_px, height_px):
        return dict(WIDE_SLIDE)
    return source_size_slide(width_px, height_px)


def fit_content_box(width_px, height_px, slide):
    slide_width = float(slide["width"])
    slide_height = float(slide["height"])
    source_aspect = width_px / height_px
    slide_aspect = slide_width / slide_height
    if source_aspect >= slide_aspect:
        width = slide_width
        height = width / source_aspect
        left = 0
        top = (slide_height - height) / 2
    else:
        height = slide_height
        width = height * source_aspect
        left = (slide_width - width) / 2
        top = 0
    return {"left": left, "top": top, "width": width, "height": height, "fit": "contain"}


def page_source_size(run_dir, page):
    source = (run_dir / page["source_image"]).resolve()
    width_px, height_px = source_size(source)
    return source, width_px, height_px


def deck_slide_layout(run_dir, deck):
    first_page = deck.get("pages", [{}])[0]
    _source, width_px, height_px = page_source_size(run_dir, first_page)
    return slide_for_source(width_px, height_px)


def page_request(run_dir, deck, page):
    page_dir = (run_dir / page["page_dir"]).resolve()
    source, width_px, height_px = page_source_size(run_dir, page)
    slide = dict(deck["slide"])
    page_id = page["page_id"]
    return {
        "schema_version": 1,
        "run_id": deck["run_id"],
        "page_id": page_id,
        "page_index": page["page_index"],
        "page_dir": str(page_dir),
        "source_image": str(source),
        "source_size_px": {"width": width_px, "height": height_px},
        "slide": slide,
        "content_box": fit_content_box(width_px, height_px, slide),
        "max_concurrent_pages": deck["max_concurrent_pages"],
        "allowed_write_scope": str(page_dir),
        "forbidden_paths": [
            str(run_dir / "deck_manifest.json"),
            str(run_dir / "page_jobs.json"),
            str(run_dir / "notes_manifest.json"),
            str(run_dir / "final"),
            str(run_dir / "input"),
        ],
        "required_outputs": {
            "manifest": str(page_dir / "manifest.json"),
            "imagegen_jobs": str(page_dir / "imagegen-jobs.json"),
            "page_pptx": str(page_dir / "page.pptx"),
            "preview": str(page_dir / "preview.png"),
            "contact_sheet": str(page_dir / "split_assets_contact.png"),
            "validation": str(page_dir / "validation.json"),
            "page_result": str(page_dir / "page_result.json"),
        },
    }


def write_page_jobs(run_dir, deck):
    jobs = {
        "schema_version": 1,
        "run_id": deck["run_id"],
        "run_status": "inputs_prepared",
        "max_concurrent_pages": deck["max_concurrent_pages"],
        "created_at": now_iso(),
        "updated_at": now_iso(),
        "pages": [],
    }
    for page in deck["pages"]:
        page_dir = run_dir / page["page_dir"]
        request_path = page_dir / "page_request.json"
        request = page_request(run_dir, deck, page)
        write_json(request_path, request)
        write_json(
            page_dir / "imagegen-jobs.json",
            {"schema_version": 1, "run_id": deck["run_id"], "page_id": page["page_id"], "jobs": []},
        )
        jobs["pages"].append(
            {
                "page_id": page["page_id"],
                "page_index": page["page_index"],
                "status": "pending",
                "page_dir": page["page_dir"],
                "source": page["source_image"],
                "page_request": rel_to_run(run_dir, request_path),
                "manifest": page["manifest"],
                "validation": page["validation"],
                "dispatch": None,
                "result": None,
                "accepted": False,
            }
        )
    write_json(run_dir / "page_jobs.json", jobs)


def upgrade_deck_manifest(deck_path, max_concurrent_pages):
    run_dir = deck_path.parent
    deck = read_json(deck_path)
    run_id = run_dir.name
    output_name = Path(deck.get("output", f"{run_id}_edited.pptx")).name
    deck.update(
        {
            "schema_version": 1,
            "run_id": run_id,
            "prepared_at": now_iso(),
            "output": f"final/{output_name}",
            "page_jobs": "page_jobs.json",
            "run_state": "run_state.json",
            "max_concurrent_pages": max_concurrent_pages,
        }
    )
    deck["slide"] = deck_slide_layout(run_dir, deck)
    for index, page in enumerate(deck.get("pages", []), start=1):
        page_id = f"page_{index:03d}"
        page["page_id"] = page_id
        page["status"] = "pending"
        page["page_request"] = f"{page['page_dir']}/page_request.json"
        page["dispatch"] = None
        page["result"] = None
        page["accepted"] = False
    save_deck(run_dir, deck)
    write_page_jobs(run_dir, deck)
    set_run_status(run_dir, "inputs_prepared", "prepared inputs and page jobs")
    return deck


def resume_pages(run_dir):
    """Called under the page state lock on a new request for the same source."""
    jobs = load_jobs(run_dir)
    if active_pages(jobs):
        raise ValueError("Editable page workers are still active; wait for them to finish")
    deck = read_json(run_dir / "deck_manifest.json")
    if not jobs.get("pages") or len(jobs["pages"]) != deck["page_count"]:
        raise ValueError("Incomplete editable page state")
    jobs["run_status"] = "inputs_prepared"
    for page in jobs["pages"]:
        if reusable_result(run_dir, page):
            continue
        page.update(status="pending", result=None, accepted=False, dispatch=None,
                    current_execution_id=None, failure=None)
    update_jobs_run_status(jobs)
    save_jobs(run_dir, jobs)
    set_run_status(run_dir, jobs["run_status"], "resumed verified page results")
    return deck


def prepare(args):
    deck_path = normalize_inputs(args.inputs, out_root=args.out_root, job_dir=args.job_dir, dpi=args.dpi)
    if not (deck_path.parent / "pages").exists():
        raise SystemExit(f"Input normalization did not create pages/: {deck_path.parent}")
    return deck_path, upgrade_deck_manifest(deck_path, args.max_concurrent_pages)


def main():
    parser = argparse.ArgumentParser(description="Create a stable image-to-editable-ppt run directory.")
    parser.add_argument("inputs", nargs="+")
    parser.add_argument("--out-root", default="output/image-to-editable-ppt")
    parser.add_argument("--job-dir")
    parser.add_argument("--dpi", type=int, default=180)
    parser.add_argument(
        "--max-concurrent-pages",
        type=int,
        default=DEFAULT_MAX_CONCURRENT_PAGES,
        help=f"Maximum page subagents that may be dispatched at the same time. Default: {DEFAULT_MAX_CONCURRENT_PAGES}.",
    )
    args = parser.parse_args()
    if args.max_concurrent_pages < 1:
        raise SystemExit("--max-concurrent-pages must be >= 1")

    run_dir = Path(args.job_dir).resolve() if args.job_dir else None
    if run_dir and run_dir.name.startswith("sim-resume-"):
        with page_jobs_lock(run_dir):
            if (run_dir / "page_jobs.json").is_file():
                deck_path = run_dir / "deck_manifest.json"
                deck = resume_pages(run_dir)
            else:
                deck_path, deck = prepare(args)
    else:
        deck_path, deck = prepare(args)
    print(deck_path)
    print(f"run_id={deck['run_id']}")
    print(f"pages={deck['page_count']}")
    print(f"max_concurrent_pages={deck['max_concurrent_pages']}")


if __name__ == "__main__":
    main()
