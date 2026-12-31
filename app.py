from datetime import datetime
import uuid
import pandas as pd
import streamlit as st
from supabase import Client, create_client

st.set_page_config(
    page_title="Warehouse Entry & Complaint Desk", page_icon="📦", layout="wide"
)

# --- 1. Supabase Connection ---
SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]
supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)


@st.cache_data(ttl=60)
def load_products():
  res = supabase.table("products").select("*").execute()
  return pd.DataFrame(res.data) if res.data else pd.DataFrame()


def load_recent_logs(limit=15):
  res = (
      supabase.table("inventory_logs")
      .select(
          "log_id, product_id, stock_quantity_raw, stock_quantity_clean,"
          " transaction_type, warehouse_location, data_status,"
          " verification_status, last_updated"
      )
      .order("last_updated", desc=True)
      .limit(limit)
      .execute()
  )
  return pd.DataFrame(res.data) if res.data else pd.DataFrame()


def get_next_log_id(prefix="LOG-", start_from=704, pad=3):
  res = supabase.table("inventory_logs").select("log_id").execute()
  max_num = start_from - 1

  if res.data:
    for row in res.data:
      raw_id = str(row.get("log_id", "")).strip().upper()
      if raw_id.startswith(prefix.upper()):
        suffix = raw_id[len(prefix) :]
        # Ignore timestamp-style IDs (e.g. 20261129073425872); only track short serials
        if suffix.isdigit() and len(suffix) <= 4:
          val = int(suffix)
          if start_from <= val <= 9999 and val > max_num:
            max_num = val

  return f"{prefix.upper()}{max_num + 1:0{pad}d}"

st.title("📦 Warehouse Stock Entry & Complaint Box")
st.caption(
    "Pushes raw stock entries to inventory_logs (leaving audit and clean fields"
    " for backend/AI processing) and logs linked complaints separately."
)

# --- 2. Load Products & Thresholds ---
products_df = load_products()

if products_df.empty:
  st.warning(
      "Could not load products table. Check database connection or table rows."
  )
  product_options = [f"PROD-{i}" for i in range(1, 26)]
  prod_meta = {}
else:
  id_col = (
      "product_id"
      if "product_id" in products_df.columns
      else products_df.columns[0]
  )
  product_options = products_df[id_col].astype(str).tolist()
  prod_meta = products_df.set_index(id_col).to_dict(orient="index")

col_left, col_right = st.columns([1.2, 1])

with col_left:
  st.subheader("1. Warehouse Stock Entry")
  selected_product = st.selectbox("Select Product", options=product_options)

  # Read min/max stock if present in products table; fallback to 15 / 500
  meta = prod_meta.get(selected_product, {})
  min_stock = int(meta.get("min_stock") or meta.get("reorder_level") or 15)
  max_stock = int(meta.get("max_stock") or 500)
  prod_name = meta.get("product_name", "")

  if prod_name:
    st.info(
        f"**{prod_name}** (`{selected_product}`) | Reference Range: **Min ="
        f" {min_stock}** | **Max = {max_stock}**"
    )
  else:
    st.info(
        f"**{selected_product}** | Reference Range: **Min = {min_stock}** |"
        f" **Max = {max_stock}**"
    )

  default_log_id = get_next_log_id(prefix="LOG-", start_from=704, pad=3)
  custom_log_id = st.text_input(
      "Log ID",
      value=default_log_id,
  )

  transaction_type = st.selectbox(
      "Transaction Type",
      options=["INBOUND", "OUTBOUND", "ADJUSTMENT", "RETURN"],
  )

  warehouse_location = st.selectbox(
      "Warehouse Location",
      options=[
          "WH-MUM-02",
          "WH-KOL-01",
          "WH-DEL-03",
          "WH-BLR-04",
      ],
  )

  # Allow negative, zero, below min, or above max for edge-case testing
  stock_quantity_raw = st.number_input(
      "Stock Quantity Raw",
      min_value=-100000,
      max_value=100000,
      value=10,
      step=1,
  )

  # --- Soft Edge-Case Detection (Does NOT block submission) ---
  edge_flags = []
  if stock_quantity_raw < 0:
    edge_flags.append(f"Negative Stock ({stock_quantity_raw} < 0)")
  if stock_quantity_raw < min_stock:
    edge_flags.append(f"Below Min Stock ({stock_quantity_raw} < {min_stock})")
  if stock_quantity_raw > max_stock:
    edge_flags.append(f"Above Max Stock ({stock_quantity_raw} > {max_stock})")
  if transaction_type == "INBOUND" and stock_quantity_raw < 0:
    edge_flags.append("Transaction Mismatch: INBOUND with negative quantity")
  if transaction_type == "OUTBOUND" and stock_quantity_raw > max_stock:
    edge_flags.append("Transaction Mismatch: OUTBOUND exceeding max stock")

  if edge_flags:
    st.warning("⚠️ **Edge Case Detected:** " + " | ".join(edge_flags))
  else:
    st.success("✅ Quantity is within normal reference bounds.")

with col_right:
  st.subheader("2. Complaint Box (Separate Escalation)")
  raise_complaint = st.checkbox(
      "Register Complaint for this Log ID",
      value=bool(edge_flags),
      help=(
          "Keeps free-form remarks and attachments separate from the"
          " inventory_logs table."
      ),
  )

  complaint_id = (
      f"CMP-{datetime.now().strftime('%Y%m%d')}-"
      f"{str(uuid.uuid4())[:5].upper()}"
  )
  complaint_reason = ""
  evidence_file = None
  camera_photo = None

  if raise_complaint:
    st.markdown(
        f"**Complaint Ticket ID:** `{complaint_id}` → Linked to"
        f" **`{custom_log_id}`**"
    )
    complaint_reason = st.text_area(
        "Warehouse / Auditor Complaint Summary",
        placeholder=(
            "Describe the discrepancy, damaged units, quarantine action, or"
            " delivery issue..."
        ),
        height=90,
    )
    upload_mode = st.radio(
        "Attach Screenshot / Photo Evidence",
        options=["Upload File (Screenshot / Image)", "Capture via Camera"],
        horizontal=True,
    )
    if upload_mode == "Upload File (Screenshot / Image)":
      evidence_file = st.file_uploader(
          "Upload screenshot or item/delivery photo",
          type=["png", "jpg", "jpeg", "webp"],
      )
    else:
      camera_photo = st.camera_input("Capture photo of item, hardware, or delivery")

st.divider()

# --- 3. Push to Supabase ---
if st.button("🚀 Push Entry to inventory_logs", type="primary"):
  try:
    now_iso = datetime.now().isoformat()

    # Core columns only; leave clean/status/verification columns as NULL
    payload = {
        "log_id": custom_log_id.strip().upper(),
        "product_id": selected_product,
        "stock_quantity_raw": int(stock_quantity_raw),
        "stock_quantity_clean": None,
        "transaction_type": transaction_type,
        "warehouse_location": warehouse_location,
        "data_status": None,
        "verification_status": None,
        "last_updated": now_iso,
    }

    supabase.table("inventory_logs").insert(payload).execute()
    st.success(f"Pushed {payload['log_id']} to inventory_logs.")

    # Separate Complaint Box Receipt (outside inventory_logs table)
    if raise_complaint:
      file_name = None
      if evidence_file is not None:
        file_name = evidence_file.name
      elif camera_photo is not None:
        file_name = f"{complaint_id}_camera.jpg"

      st.session_state.setdefault("complaints_log", []).insert(
          0,
          {
              "complaint_id": complaint_id,
              "log_id": payload["log_id"],
              "product_id": selected_product,
              "raw_qty": int(stock_quantity_raw),
              "flags": ", ".join(edge_flags) if edge_flags else "Manual Flag",
              "reason": complaint_reason.strip() or "(No text note entered)",
              "evidence": file_name or "No attachment",
              "status": "Registered - Pending Verification",
              "timestamp": now_iso,
          },
      )
      st.info(
          f"Complaint {complaint_id} registered for Log ID {payload['log_id']}."
      )

  except Exception as e:
    st.error(f"Insert failed: {e}")

# --- 4. Live Views ---
st.subheader("3. Live inventory_logs (Latest 15 Rows)")
logs_df = load_recent_logs(15)
if not logs_df.empty:
  st.dataframe(logs_df, use_container_width=True)
else:
  st.info("No rows found in inventory_logs.")

if st.session_state.get("complaints_log"):
  st.subheader("4. Session Complaint Queue (Separate from Database Table)")
  st.dataframe(
      pd.DataFrame(st.session_state["complaints_log"]), use_container_width=True
  )
