import pandas as pd
import numpy as np
from scipy.stats import skew
from pathlib import Path
import json
import warnings
import sys

sys.path.append(str(Path(__file__).parent.parent))
from core.data_loader import smart_load_dataset
from ace_v4.performance.config import PerformanceConfig

def _is_probable_datetime(series: pd.Series, min_success_ratio: float = 0.8) -> bool:
    """Return True when most non-null values parse as datetimes without raising warnings."""
    non_null = series.dropna()
    if non_null.empty:
        return False

    parse_attempts = (
        {"format": "mixed", "errors": "coerce"},  # pandas >= 2.1
        {"errors": "coerce"},  # fallback for older pandas
    )

    for kwargs in parse_attempts:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", category=UserWarning)
                parsed = pd.to_datetime(non_null, **kwargs)
        except (TypeError, ValueError):
            continue

        if parsed.notna().mean() >= min_success_ratio:
            return True

    return False

def scan_dataset(file_path: str, sample_size: int = 5, corr_threshold: float = 0.4):
    """Return a compact summary for the Schema Interpreter."""
    scan, _ = scan_dataset_with_frame(file_path, sample_size, corr_threshold)
    return scan


def scan_dataset_with_frame(file_path: str, sample_size: int = 5, corr_threshold: float = 0.4):
    """Return the scan and its input frame so the scanner can profile the same rows."""
    try:
        config = PerformanceConfig()
        df = smart_load_dataset(file_path, config=config)
    except Exception as e:
        return {"error": f"Failed to load dataset: {str(e)}"}, None

    result = {
        "dataset_info": {},
        "basic_types": {
            "numeric": [],
            "categorical": [],
            "datetime": [],
            "text": []
        },
        "stats": {},
        "relationships": {
            "correlations": {},
            "strong_pairs": []
        },
        "warnings": {
            "missing_numeric": False,
            "low_row_count": False,
            "suspected_data_issues": []
        }
    }

    # Dataset info
    result["dataset_info"] = {
        "name": Path(file_path).stem,
        "path": str(file_path),
        "row_count": df.shape[0],
        "column_count": df.shape[1],
        "sample_rows": df.head(sample_size).to_dict(orient="records")
    }

    # Detect column types
    for col in df.columns:
        # Try numeric
        try:
            # Check if it can be converted to numeric (ignoring NaNs)
            pd.to_numeric(df[col].dropna())
            # If successful, check if it's not actually boolean or categorical-like numbers if needed
            # For now, following the prompt's logic: if parses as numbers -> numeric
            result["basic_types"]["numeric"].append(col)
            continue
        except Exception:
            pass

        if _is_probable_datetime(df[col]):
            result["basic_types"]["datetime"].append(col)
            continue

        # Categorical or text?
        if df[col].dtype == "object":
            if df[col].nunique() <= (df.shape[0] * 0.5):
                result["basic_types"]["categorical"].append(col)
            else:
                result["basic_types"]["text"].append(col)
        else:
            # Fallback for other types (bool, etc)
            result["basic_types"]["categorical"].append(col)

    # Numeric stats
    for col in result["basic_types"]["numeric"]:
        # Force conversion to ensure we handle mixed types that passed the try/except check
        series = pd.to_numeric(df[col], errors="coerce")
        
        # Skip if all NaNs
        if series.dropna().empty:
            continue
            
        result["stats"][col] = {
            "mean": float(series.mean()),
            "median": float(series.median()),
            "std": float(series.std()),
            "min": float(series.min()),
            "max": float(series.max()),
            "skew": float(skew(series.dropna())) if series.dropna().shape[0] > 1 else 0,
            "missing_rate": float(series.isna().mean())
        }

    # Correlations - PHASE 9: Dimensionality Gate
    if len(result["basic_types"]["numeric"]) > 1:
        # Select only numeric columns for correlation
        numeric_df = df[result["basic_types"]["numeric"]].apply(pd.to_numeric, errors='coerce')
        
        # DIMENSIONALITY GATE: Handle high-dimensional datasets efficiently
        n_numeric = len(result["basic_types"]["numeric"])
        DIMENSIONALITY_THRESHOLD = 500
        
        if n_numeric > DIMENSIONALITY_THRESHOLD:
            # High-dimensional mode: Use variance-based feature selection
            print(f"[DIMENSIONALITY GATE] High dimensionality detected: {n_numeric} columns")
            print(f"[DIMENSIONALITY GATE] Switching to heuristic correlation mode (top 50 variance features)")
            
            # Calculate variances
            variances = numeric_df.var()
            
            # Select top 50 features by variance
            top_features = variances.nlargest(50).index.tolist()
            numeric_df_reduced = numeric_df[top_features]
            
            # Calculate correlations only for top features
            corr_matrix = numeric_df_reduced.corr()
            
            # Add metadata about dimensionality mode
            result["dimensionality_mode"] = "heuristic"
            result["total_numeric_features"] = n_numeric
            result["analyzed_features"] = len(top_features)
            result["performance_note"] = f"Analyzed top {len(top_features)} features by variance to optimize performance"
        else:
            # Standard mode: Full correlation matrix
            corr_matrix = numeric_df.corr()
            result["dimensionality_mode"] = "standard"

        for col in corr_matrix.columns:
            result["relationships"]["correlations"][col] = {}
            for col2 in corr_matrix.columns:
                if col == col2:
                    continue
                corr_val = corr_matrix.loc[col, col2]
                
                # Handle NaN correlations (constant columns)
                if pd.isna(corr_val):
                    continue
                    
                result["relationships"]["correlations"][col][col2] = float(corr_val)

                if abs(corr_val) >= corr_threshold:
                    result["relationships"]["strong_pairs"].append([col, col2])

    # Warnings
    if len(result["basic_types"]["numeric"]) == 0:
        result["warnings"]["missing_numeric"] = True

    if df.shape[0] < 50:
        result["warnings"]["low_row_count"] = True

    return result, df

def save_scan_output(scan_result, output_path="data/schema_scan_output.json"):
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w") as f:
        json.dump(scan_result, f, indent=4)

if __name__ == "__main__":
    # Test with the banking data we prepared earlier
    test_file = "data/customer_data.csv" 
    if Path(test_file).exists():
        print(f"Scanning {test_file}...")
        scan = scan_dataset(test_file)
        save_scan_output(scan)
        print("Scan complete. Saved to data/schema_scan_output.json")
    else:
        print(f"Test file {test_file} not found.")
