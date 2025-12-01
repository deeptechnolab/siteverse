frappe.ui.form.on("Test", {
    doctype_list(frm) {
        if (!frm.doc.doctype_list) {
            frm.fields_dict["links"].$wrapper.html("");
            return;
        }

        // Load selected doctype structure
        frm.fields_dict["links"].$wrapper.html("");
        load_structure(frm.doc.doctype_list, frm, 0);
    }
});


// ========================================
// Load fields for a doctype (recursive)
// ========================================
function load_structure(doctype_name, frm, level = 0) {

    // 👉 STOP infinite loop
    if (visited_doctypes.includes(doctype_name)) {
        console.warn("Skipping already processed doctype:", doctype_name);
        return;
    }
    visited_doctypes.push(doctype_name);   // mark visited

    frappe.call({
        method: "frappe.client.get",
        args: {
            doctype: "DocType",
            name: doctype_name
        },
        callback(r) {
            console.log(r.message)
            if (!r.message) return;

            let fields = r.message.fields;

            // Only Link + Table fields
            let link_fields = fields.filter(df => df.fieldtype === "Link");
            let table_fields = fields.filter(df => df.fieldtype === "Table");

            let html = `
                <div style="margin-left:${level * 25}px; margin-top:15px;">
                    <h4>${doctype_name}</h4>
                    ${render_table(link_fields, table_fields)}
                </div>
            `;

            frm.fields_dict["links"].$wrapper.append(html);

            setTimeout(() => attach_buttons(frm), 100);

            // RECURSION only for non-visited doctypes
            link_fields.forEach(df => {
                if (df.options && !visited_doctypes.includes(df.options)) {
                    load_structure(df.options, frm, level + 1);
                }
            });

            table_fields.forEach(df => {
                if (df.options && !visited_doctypes.includes(df.options)) {
                    load_structure(df.options, frm, level + 1);
                }
            });
        }
    });
}


// ========================================
// Render Link + Table fields only
// ========================================
function render_table(link_fields, table_fields) {
    let html = `
        <table class="table table-bordered table-striped">
            <thead>
                <tr>
                    <th>Label</th>
                    <th>Fieldname</th>
                    <th>Type</th>
                    <th>Options</th>
                    <th>Action</th>
                </tr>
            </thead>
            <tbody>
    `;

    // Link Fields
    link_fields.forEach(df => {
        html += `
            <tr>
                <td>${df.label}</td>
                <td>${df.fieldname}</td>
                <td>Link</td>
                <td>${df.options}</td>
                <td>
                    <button class="btn btn-primary sync-btn"
                        data-doctype="${df.options}">
                        Sync ${df.options}
                    </button>
                </td>
            </tr>
        `;
    });

    // Child Table Fields
    table_fields.forEach(df => {
        html += `
            <tr>
                <td>${df.label}</td>
                <td>${df.fieldname}</td>
                <td>Child Table</td>
                <td>${df.options}</td>
                <td>
                    <button class="btn btn-warning sync-btn"
                        data-doctype="${df.options}">
                        Sync Child ${df.options}
                    </button>
                </td>
            </tr>
        `;
    });

    html += "</tbody></table>";
    return html;
}


// ========================================
// Button click → call server
// ========================================
function attach_buttons(frm) {
    frm.fields_dict["links"].$wrapper.find(".sync-btn").off().on("click", function () {

        let target_doctype = $(this).data("doctype");

        frappe.call({
            method: "yourapp.yourmodule.doctype.data_sync.data_sync.sync_doctype",
            args: {
                doctype: target_doctype,
                parent_doctype: frm.doc.doctype_list,
                docname: frm.doc.name
            },
            callback(r) {
                frappe.msgprint(r.message);
            }
        });
    });
}
