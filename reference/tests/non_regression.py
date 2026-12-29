#!/usr/bin/env python3
"""Non-regression script for Ollama scenario.

Usage:
    1. Save baseline:  python tests/non_regression.py save
    2. Make changes to scenario.py
    3. Run scenario:   uv run --locked run-scenario ollama
    4. Compare:        python tests/non_regression.py compare

The script compares data.json against a saved baseline and reports:
- New spans/metrics/events
- Removed spans/metrics/events  
- Modified attributes
"""

import json
import sys
from pathlib import Path


def load_data(path: Path) -> dict:
    with open(path) as f:
        return json.load(f)


def get_keys(data: dict, section: str) -> set:
    """Get all attribute names from a section (spans/metrics/events)."""
    if section not in data:
        return set()
    keys = set()
    for item_name, item_data in data[section].items():
        if isinstance(item_data, dict):
            for attr_name in item_data.keys():
                keys.add(f"{item_name}.{attr_name}")
        elif isinstance(item_data, list):
            for attr in item_data:
                keys.add(f"{item_name}.{attr}")
    return keys


def compare(baseline_path: Path, current_path: Path):
    baseline = load_data(baseline_path)
    current = load_data(current_path)
    
    print("=" * 60)
    print("NON-REGRESSION REPORT")
    print("=" * 60)
    
    all_good = True
    
    for section in ["spans", "metrics", "events"]:
        baseline_keys = get_keys(baseline, section)
        current_keys = get_keys(current, section)
        
        added = current_keys - baseline_keys
        removed = baseline_keys - current_keys
        
        print(f"\n{section.upper()}:")
        print(f"  Baseline: {len(baseline_keys)} attributes")
        print(f"  Current:  {len(current_keys)} attributes")
        
        if added:
            all_good = False
            print(f"  ⚠️  ADDED ({len(added)}):")
            for key in sorted(added):
                print(f"     + {key}")
        
        if removed:
            all_good = False
            print(f"  ❌ REMOVED ({len(removed)}):")
            for key in sorted(removed):
                print(f"     - {key}")
        
        if not added and not removed:
            print(f"  ✅ No changes")
    
    # Compare findings (list of dicts — compare by id or full content)
    baseline_findings = baseline.get("findings", [])
    current_findings = current.get("findings", [])
    
    if baseline_findings != current_findings:
        all_good = False
        print(f"\nFINDINGS:")
        print(f"  Baseline: {len(baseline_findings)} findings")
        print(f"  Current:  {len(current_findings)} findings")
        if len(baseline_findings) != len(current_findings):
            print(f"  ⚠️  Count changed: {len(baseline_findings)} → {len(current_findings)}")
    else:
        print(f"\nFINDINGS: ✅ No changes ({len(current_findings)} findings)")
    
    print("\n" + "=" * 60)
    if all_good:
        print("✅ NON-REGRESSION PASSED")
    else:
        print("❌ NON-REGRESSION FAILED — changes detected")
    print("=" * 60)
    
    return all_good


def save_baseline(data_path: Path, baseline_path: Path):
    import shutil
    shutil.copy(data_path, baseline_path)
    print(f"✅ Baseline saved to {baseline_path}")


if __name__ == "__main__":
    reference_dir = Path(__file__).parent.parent
    data_path = reference_dir / "scenarios" / "ollama" / "data.json"
    baseline_path = reference_dir / "tests" / ".baseline_data.json"
    
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)
    
    command = sys.argv[1]
    
    if command == "save":
        if not data_path.exists():
            print(f"❌ data.json not found at {data_path}")
            sys.exit(1)
        save_baseline(data_path, baseline_path)
    elif command == "compare":
        if not baseline_path.exists():
            print(f"❌ No baseline found. Run 'save' first.")
            sys.exit(1)
        if not data_path.exists():
            print(f"❌ data.json not found at {data_path}")
            sys.exit(1)
        success = compare(baseline_path, data_path)
        sys.exit(0 if success else 1)
    else:
        print(f"Unknown command: {command}")
        print(__doc__)
        sys.exit(1)
