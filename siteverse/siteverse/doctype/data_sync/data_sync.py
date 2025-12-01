import frappe
import json
from frappe.model.document import Document
from frappe.integrations.utils import make_post_request
from frappe.utils import (
    today,
    getdate,
    now_datetime,
    now,
)
from frappe.utils.background_jobs import enqueue
from frappe.utils import cstr


class DataSync(Document):
    """DocType class placeholder"""
    pass


# ----------------------
# Data Sync Log helpers
# ----------------------
def create_data_sync_log(parent_data_sync, synced_doctype, record_name, target_site, status="Queued", error_message=""):
    """Create and insert a Data Sync Log doc and return it."""
    log = frappe.get_doc({
        "doctype": "Data Sync Log",
        "data_sync_reference": parent_data_sync,
        "synced_doctype": synced_doctype,
        "record_name": record_name,
        "target_site": target_site,
        "status": status,
        "error_message": error_message or ""
    })
    log.insert(ignore_permissions=True)
    return log


def update_data_sync_log(log_name, status=None, error_message=None, start_time=None, end_time=None):
    """Update Data Sync Log fields and compute duration minutes when possible."""
    updates = {}
    if status is not None:
        updates["status"] = status
    if error_message is not None:
        updates["error_message"] = error_message
    if start_time is not None:
        updates["start_time"] = start_time
    if end_time is not None:
        updates["end_time"] = end_time

    # compute duration in minutes if start & end present
    try:
        if updates.get("start_time") and updates.get("end_time"):
            st = updates.get("start_time")
            en = updates.get("end_time")
            # convert to datetime if strings
            if isinstance(st, str):
                st_dt = frappe.utils.get_datetime(st)
            else:
                st_dt = st
            if isinstance(en, str):
                en_dt = frappe.utils.get_datetime(en)
            else:
                en_dt = en
            duration_min = (en_dt - st_dt).total_seconds() / 60.0
            updates["duration_minutes"] = round(duration_min, 2)
    except Exception:
        # if computation fails, ignore duration
        pass

    if updates:
        frappe.db.set_value("Data Sync Log", log_name, updates)
        frappe.db.commit()

# bench get-app https://harsh60@bitbucket.org/namstejiwork/sbw_api.git --branch Production-manikchand
 # ----------------------
# Dependency collection
# ----------------------
def collect_links_from_doc(doc, deps_set):
    """
    Add to deps_set tuples (doctype, name) for:
      - Link fields on doc
      - Link fields inside child-table rows (one level)
    """
    try:
        meta = frappe.get_meta(doc.doctype)
    except Exception:
        return

    for df in meta.fields:
        # direct Link fields
        if df.fieldtype == "Link":
            val = doc.get(df.fieldname)
            if val:
                deps_set.add((df.options, val))

        # child table -> inspect child doctype's Link fields
        if df.fieldtype == "Table":
            child_rows = doc.get(df.fieldname) or []
            # fetch child meta once
            try:
                child_meta = frappe.get_meta(df.options)
            except Exception:
                child_meta = None

            if child_meta:
                for row in child_rows:
                    for cdf in child_meta.fields:
                        if cdf.fieldtype == "Link":
                            child_val = row.get(cdf.fieldname)
                            if child_val:
                                deps_set.add((cdf.options, child_val))


def collect_dependencies_for_doctype(doctype, limit=None):
    """Collect unique (doctype, name) dependencies across all records of a given doctype."""
    deps = set()
    # Fetch all records (limit optional)
    records = frappe.get_all(doctype, fields=["name"], limit_page_length=limit or 0)
    for r in records:
        try:
            doc = frappe.get_doc(doctype, r.name)
            collect_links_from_doc(doc, deps)
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"Collect Dependencies Failed: {doctype}:{r.name}")
    return deps


# ----------------------
# Status calculation helper
# ----------------------
def calculate_status(logs):
    """
    logs: list/dicts with {"status": "Success"|"Failed"|...}
    Returns: "Success" | "Failed" | "Partial Success"
    """
    statuses = {l.get("status") for l in logs}
    if not statuses:
        return "Failed"
    if statuses == {"Success"}:
        return "Success"
    if statuses == {"Failed"}:
        return "Failed"
    return "Partial Success"


# ------------------------------------------------------------------------
# MAIN ORCHESTRATOR
# ------------------------------------------------------------------------
@frappe.whitelist()
def sync_selected_doctype_with_dependency_logs(doctype, data_sync_name=None, target_url=None, api_key=None, api_secret=None):
    """
    Orchestrator:
      - If data_sync_name provided: use Instances child table from Data Sync record to iterate multiple targets.
      - If not: use provided target_url/api_key/api_secret directly.
      - Collect dependencies, create Data Sync Log entries for each dependency and parent record.
      - Sync dependencies first, then parent records.
      - Return a summary including final status (Success / Failed / Partial Success).
    """
    dependency_results = []
    parent_results = []
    try:
        # If Data Sync record provided, iterate its Instances
        if data_sync_name:
            ds = frappe.get_doc("Data Sync", data_sync_name)
            instance_rows = frappe.get_all(
                "Instances List",
                filters={"parent": ds.name, "parenttype": "Data Sync"},
                fields=["instance"]
            )
            if not instance_rows:
                frappe.throw("No instances configured for this Data Sync.")

            overall_instances = []
            for row in instance_rows:
                instance_name = row.get("instance")
                try:
                    inst_doc = frappe.get_doc("Instances", instance_name)
                except Exception:
                    overall_instances.append({"instance": instance_name, "status": "Instance Not Found"})
                    continue

                # target_url, api_key, api_secret: try to get decrypted password first for secret, fallback to data field
                target_url_inst = getattr(inst_doc, "instance", None)
                api_key_inst = getattr(inst_doc, "api_key", None)
                api_secret_inst = getattr(inst_doc, "api_secret", None)               

                if not all([target_url_inst, api_key_inst, api_secret_inst]):
                    overall_instances.append({"instance": instance_name, "status": "Missing credentials"})
                    continue

                # call inner flow on this instance (blocking)
                try:
                    res = _sync_for_instance(doctype, data_sync_name, target_url_inst, api_key_inst, api_secret_inst)
                    overall_instances.append({"instance": instance_name, "status": "Triggered", "result": res})
                except Exception as e:
                    frappe.log_error(frappe.get_traceback(), f"Sync for instance failed: {instance_name}")
                    overall_instances.append({"instance": instance_name, "status": "Failed to start", "error": str(e)})

            # compute overall status across instances: consider Partial Success if mix
            all_instance_statuses = []
            for inst in overall_instances:
                # collect instance-level final result statuses if present
                if inst.get("result") and isinstance(inst["result"], dict):
                    all_instance_statuses.append(inst["result"].get("final_status", "Failed"))
                else:
                    all_instance_statuses.append(inst.get("status", "Failed"))

            final = calculate_status([{"status": s} for s in all_instance_statuses])
            return {
                "status": final,
                "instances": overall_instances
            }

        # If no data_sync_name, require direct credentials
        if not all([target_url, api_key, api_secret]):
            frappe.throw("Target URL, API Key, and API Secret are required.")

        # Single-instance synchronisation flow
        return _sync_for_instance(doctype, data_sync_name or frappe.utils.generate_hash(), target_url, api_key, api_secret)

    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "Sync Orchestrator Failed")
        return {"status": "Failed", "error": str(e)}


def _sync_for_instance(doctype, data_sync_reference, target_url, api_key, api_secret):
    """
    Internal helper to sync one doctype to a single instance.
    Returns dict with detailed results and final_status.
    """
    dependency_results = []
    parent_results = []
    try:
        # 1) collect dependencies across all docs of the doctype
        deps = collect_dependencies_for_doctype(doctype)

        # 2) create a Data Sync Log for each dependency and attempt to sync
        dep_logs = []
        for linked_doctype, linked_name in sorted(deps):
            log = create_data_sync_log(data_sync_reference, linked_doctype, linked_name, target_url, status="Queued")
            dep_logs.append(log)

        for log in dep_logs:
            st = now()
            frappe.db.set_value("Data Sync Log", log.name, "start_time", st)
            frappe.db.commit()
            try:
                # ensure and sync the linked record (recursively)
                ensure_and_sync_record(log.synced_doctype, log.record_name, target_url, api_key, api_secret, synced=set())
                update_data_sync_log(log.name, status="Success", start_time=st, end_time=now())
                dependency_results.append({"name": log.record_name, "doctype": log.synced_doctype, "status": "Success"})
            except Exception as e:
                update_data_sync_log(log.name, status="Failed", error_message=str(e), start_time=st, end_time=now())
                dependency_results.append({"name": log.record_name, "doctype": log.synced_doctype, "status": "Failed", "error": str(e)})
                # continue with other dependencies

        # 3) After dependencies attempted, sync parent records (the doctype itself)
        has_parent_field = any(df.fieldname == "parent" for df in frappe.get_meta(doctype).fields)
        if has_parent_field:
            records = get_hierarchical_fifo_order(doctype)
        else:
            records = frappe.get_all(doctype, fields=["name", "creation"], order_by="creation asc")

        synced = set()
        for record in records:
            # create parent log
            parent_log = create_data_sync_log(data_sync_reference, doctype, record["name"], target_url, status="Queued")
            st = now()
            frappe.db.set_value("Data Sync Log", parent_log.name, "start_time", st)
            frappe.db.commit()
            try:
                doc = frappe.get_doc(doctype, record["name"])
                deep_sync_dependencies(doc, target_url, api_key, api_secret, synced)
                update_data_sync_log(parent_log.name, status="Success", start_time=st, end_time=now())
                parent_results.append({"name": record["name"], "status": "Success"})
            except Exception as e:
                update_data_sync_log(parent_log.name, status="Failed", error_message=str(e), start_time=st, end_time=now())
                parent_results.append({"name": record["name"], "status": "Failed", "error": str(e)})

        # final compute
        final_status = calculate_status(dependency_results + parent_results)
        return {
            "final_status": final_status,
            "dependencies": dependency_results,
            "parents": parent_results,
            "dependencies_count": len(dependency_results),
            "records_count": len(parent_results)
        }

    except Exception as e:
        frappe.log_error(frappe.get_traceback(), "Sync _for_instance Failed")
        return {"final_status": "Failed", "error": str(e)}


# ------------------------------------------------------------------------
# RECURSIVE DEPENDENCY SYNC
# ------------------------------------------------------------------------
def deep_sync_dependencies(doc, target_url, api_key, api_secret, synced=None, depth=0):
    """
    Recursively resolves and syncs:
      - link fields on the doc
      - child table rows (and their link fields)
      - nested link dependencies (link -> link)
      - then sends the doc itself
    """
    if synced is None:
        synced = set()

    key = (doc.doctype, doc.name)
    if key in synced:
        return
    synced.add(key)

    indent = "  " * depth
    frappe.logger().info(f"{indent}🔁 Processing {doc.doctype}: {doc.name}")

    # sync direct link fields
    for link in get_link_dependencies(doc):
        frappe.logger().info(f"{indent}🔗 Found Link → {link['doctype']}: {link['name']}")
        ensure_and_sync_record(link["doctype"], link["name"], target_url, api_key, api_secret, synced, depth + 1)

    # sync child table rows
    meta = frappe.get_meta(doc.doctype)
    for table_df in meta.fields:
        if table_df.fieldtype == "Table":
            child_rows = doc.get(table_df.fieldname, [])
            for child in child_rows:
                frappe.logger().info(f"{indent}🧩 Syncing Child Row in {table_df.fieldname}")
                deep_sync_dependencies(child, target_url, api_key, api_secret, synced, depth + 1)

    # send the main doc
    send_to_target(doc, target_url, api_key, api_secret)
    frappe.logger().info(f"{indent}✅ Sent {doc.doctype}: {doc.name}")


def ensure_and_sync_record(doctype, name, target_url, api_key, api_secret, synced, depth=0):
    """
    Ensure that a linked record exists on target by:
      - checking on target
      - if not present, fetch locally and deep_sync_dependencies on it (so its own links/children are synced first)
    """
    if not doctype or not name:
        return
    if (doctype, name) in synced:
        return

    indent = "  " * depth
    frappe.logger().info(f"{indent}🔍 Ensuring {doctype}: {name}")

    # if exists on target, mark synced
    if check_exists_on_target(doctype, name, target_url, api_key, api_secret):
        frappe.logger().info(f"{indent}✔️ Exists on target: {doctype} {name}")
        synced.add((doctype, name))
        return

    try:
        linked_doc = frappe.get_doc(doctype, name)
        frappe.logger().info(f"{indent}🪄 Creating linked {doctype}: {name}")
        deep_sync_dependencies(linked_doc, target_url, api_key, api_secret, synced, depth + 1)
    except frappe.DoesNotExistError:
        frappe.logger().warning(f"{indent}⚠️ Missing in source {doctype}: {name}")
    except Exception as e:
        frappe.log_error(frappe.get_traceback(), f"❌ Linked record failed {doctype}:{name}")
        frappe.logger().error(f"{indent}❌ Could not sync {doctype}:{name} — {e}")


# ------------------------------------------------------------------------
# TARGET SITE COMMUNICATION
# ------------------------------------------------------------------------
def check_exists_on_target(doctype, name, target_url, api_key, api_secret):
    """Return True if the record exists on the target site (via frappe.client.get_value)."""
    if not target_url.endswith("/"):
        target_url += "/"
    try:
        response = make_post_request(
            url=f"{target_url}api/method/frappe.client.get_value",
            headers={"Authorization": f"token {api_key}:{api_secret}"},
            json={"doctype": doctype, "fieldname": "name", "filters": {"name": name}},
        )
        return bool(response and response.get("message"))
    except Exception:
        return False


def send_to_target(doc, target_url, api_key, api_secret):
    """Send a JSON-safe doc to the target site's receive method (handles naming_series)."""
    if not target_url.endswith("/"):
        target_url += "/"

    safe_doc = make_json_safe(doc.as_dict())
    endpoint = f"{target_url}api/method/silverblue_otp.api.test.receive_synced_doc"

    # Remove internal system fields
    for key in ["creation", "modified", "owner", "modified_by", "idx"]:
        safe_doc.pop(key, None)

    # If already exists, skip
    if check_exists_on_target(doc.doctype, safe_doc.get("name"), target_url, api_key, api_secret):
        frappe.logger().info(f"🔁 Skipping existing {doc.doctype}: {doc.name}")
        return

    # Remove source name to allow target naming series to handle naming if needed
    safe_doc.pop("name", None)

    try:
        response = make_post_request(
            url=endpoint,
            headers={"Authorization": f"token {api_key}:{api_secret}"},
            json={"doctype": doc.doctype, "doc": safe_doc},
        )
        if isinstance(response, dict) and response.get("status") == "success":
            frappe.logger().info(f"✅ Synced {doc.doctype}: {doc.name}")
        else:
            frappe.logger().warning(f"⚠️ Unexpected response while sending {doc.doctype}:{doc.name}: {response}")
    except Exception:
        frappe.log_error(frappe.get_traceback(), f"Send failed for {doc.doctype}:{doc.name}")
        raise


# ------------------------------------------------------------------------
# UTILITIES
# ------------------------------------------------------------------------
def get_hierarchical_fifo_order(doctype):
    """Return Tree records in parent-first FIFO order."""
    records = frappe.get_all(doctype, fields=["name", "parent", "creation"])
    children_map = {}
    for r in records:
        parent = r.get("parent") or None
        children_map.setdefault(parent, []).append(r)

    ordered = []
    def traverse(parent=None):
        for child in sorted(children_map.get(parent, []), key=lambda x: x.get("creation")):
            ordered.append(child)
            traverse(child["name"])
    traverse()
    return ordered


def get_link_dependencies(doc):
    """Return list of link field dependencies for this document (simple detection)."""
    links = []
    meta = frappe.get_meta(doc.doctype)
    for df in meta.fields:
        if df.fieldtype == "Link" and doc.get(df.fieldname):
            links.append({"doctype": df.options, "name": doc.get(df.fieldname)})
    return links


def make_json_safe(obj):
    """Convert complex types to JSON-safe types for transfer."""
    if isinstance(obj, dict):
        return {k: make_json_safe(v) for k, v in obj.items()}
    elif isinstance(obj, list):
        return [make_json_safe(v) for v in obj]
    elif hasattr(obj, "isoformat"):
        return obj.isoformat()
    elif isinstance(obj, (int, float, str, type(None))):
        return obj
    else:
        return cstr(obj)


# ------------------------------------------------------------------------
# Optional: scheduler hook (keeps previous update_repeat_sync_data if used)
# ------------------------------------------------------------------------
@frappe.whitelist()
def update_repeat_sync_data():
    """
    Runs through Data Sync records with enable_scheduling and enqueues syncs.
    Keeps the previous logic you used — here included for convenience.
    """
    from frappe.utils import getdate, today

    results = []
    try:
        today_date = getdate(today())

        data_sync_list = frappe.get_all(
            "Data Sync",
            filters={"enable_scheduling": 1},
            fields=["name", "doctype_list", "repeat_type", "repeat_every", "custom_recurrence", "day", "sync_date"]
        )

        for ds in data_sync_list:
            repeat_type = ds.repeat_type
            sync_date = getdate(ds.sync_date) if ds.sync_date else None
            should_sync = False

            if repeat_type == "Does not repeat":
                if sync_date and today_date == sync_date:
                    should_sync = True
                else:
                    continue
            elif repeat_type == "Daily":
                should_sync = (not sync_date) or (today_date > sync_date)
            elif repeat_type == "Weekly":
                if ds.day:
                    weekday_map = {"Monday":0,"Tuesday":1,"Wednesday":2,"Thursday":3,"Friday":4,"Saturday":5,"Sunday":6}
                    scheduled_weekday = weekday_map.get(ds.day)
                    if today_date.weekday() == scheduled_weekday and ((not sync_date) or today_date > sync_date):
                        should_sync = True
            elif repeat_type == "Monthly":
                if not sync_date:
                    should_sync = True
                elif today_date.day == sync_date.day and today_date > sync_date:
                    should_sync = True
            elif repeat_type == "Custom":
                repeat_every = ds.repeat_every or 1
                custom_recurrence = ds.custom_recurrence or "Day"
                if not sync_date:
                    should_sync = True
                else:
                    delta_days = (today_date - sync_date).days
                    if custom_recurrence == "Day" and delta_days >= repeat_every:
                        should_sync = True
                    elif custom_recurrence == "Week" and delta_days >= 7 * repeat_every:
                        should_sync = True
                    elif custom_recurrence == "Month" and delta_days >= 30 * repeat_every:
                        should_sync = True

            if should_sync:
                try:
                    # gather instances for this data sync and enqueue per instance
                    instance_rows = frappe.get_all("Instances List", filters={"parent": ds.name, "parenttype": "Data Sync"}, fields=["instance"])
                    if not instance_rows:
                        results.append({"data_sync": ds.name, "status": "No instances linked"})
                        continue

                    for row in instance_rows:
                        inst = frappe.get_doc("Instances", row.instance)
                        # try decrypted secret first; fallback to plain field
                        # try:
                        #     secret = frappe.utils.password.get_decrypted_password("Instances", inst.name, "api_secret")
                        # except Exception:
                        secret = getattr(inst, "api_secret", None)

                        if not all([inst.instance, inst.api_key, secret]):
                            results.append({"instance": row.instance, "status": "Missing credentials"})
                            continue

                        enqueue(
                            sync_selected_doctype_with_dependency_logs,
                            queue="long",
                            timeout=900,
                            doctype=ds.doctype_list,
                            data_sync_name=ds.name,
                            target_url=inst.instance,
                            api_key=inst.api_key,
                            api_secret=secret
                        )

                    frappe.db.set_value("Data Sync", ds.name, "sync_date", today_date)
                    frappe.db.commit()
                    results.append({"data_sync": ds.name, "status": "Enqueued"})

                except Exception as e:
                    frappe.log_error(frappe.get_traceback(), f"Failed scheduling for {ds.name}")
                    results.append({"data_sync": ds.name, "status": "Failed", "error": str(e)})

        return results

    except Exception:
        frappe.log_error(frappe.get_traceback(), "update_repeat_sync_data Failed")
        return [{"status": "Failed", "error": "See logs"}]
