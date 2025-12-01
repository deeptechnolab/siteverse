frappe.ui.form.on("Data Sync", {
	refresh(frm) {
		//         frm.add_custom_button("tets",async function getCustomer() {
		//    const main_meta = await frappe.db.get_doc('DocType', frm.doc.doctype_list);
		// const records = await frappe.db.get_list(frm.doc.doctype_list, { fields: ['*'], limit:5 });

		//     console.log(main_meta,records);
		//     console.log("This runs AFTER the customer is fetched!");
		// })
		// if (frm.doc.doctype_list) {
		// 	frm.add_custom_button("Sync Records to Target Site", async function () {
		// 		frappe.prompt(
		// 			[
		// 				{
		// 					fieldname: "target_url",
		// 					label: "Target Site URL",
		// 					fieldtype: "Data",
		// 					reqd: 1,
		// 				},
		// 				{ fieldname: "api_key", label: "API Key", fieldtype: "Data", reqd: 1 },
		// 				{
		// 					fieldname: "api_secret",
		// 					label: "API Secret",
		// 					fieldtype: "Password",
		// 					reqd: 1,
		// 				},
		// 			],
		// 			async (values) => {
		// 				frappe.call({
		// 					method: "siteverse.siteverse.doctype.data_sync.data_sync.sync_selected_doctype_with_dependency_logs",
		// 					args: {
		// 						doctype: frm.doc.doctype_list,
		// 						target_url: values.target_url,
		// 						api_key: values.api_key,
		// 						api_secret: values.api_secret,
		// 					},
		// 					freeze: true,
		// 					freeze_message: "Syncing records...",
		// 					callback: (r) => {
		// 						if (r.message) {
		// 							frappe.msgprint(r.message);
		// 						}
		// 					},
		// 				});
		// 			}
		// 		);
		// 	});
		// }

		if (frm.doc.doctype_list) {
			frm.add_custom_button("Sync Records to Target Site", async function () {
				frappe.call({
					method: "siteverse.siteverse.doctype.data_sync.data_sync.sync_selected_doctype_with_dependency_logs",
					args: {
						doctype: frm.doc.doctype_list,
						data_sync_name: frm.doc.name, 
					},
					freeze: true,
					freeze_message: "Syncing dependencies & parent records...",

					callback: (r) => {
						if (!r || !r.message) {
							frappe.msgprint("No response received. Check server logs.");
							return;
						}

						let msg =
							typeof r.message === "string"
								? r.message
								: JSON.stringify(r.message, null, 2);

						frappe.msgprint({
							title: __("Sync Result"),
							message: `<pre style="white-space:pre-wrap">${frappe.utils.escape_html(
								msg
							)}</pre>`,
							indicator: "green",
						});

						frappe.set_route("List", "Data Sync Log", {
							data_sync_reference: frm.doc.name,
						});
					},

					error: (err) => {
						console.error(err);
						frappe.msgprint({
							title: __("Sync Failed"),
							message: __("Error occurred. Check server logs."),
							indicator: "red",
						});
					},
				});
			});
		}

		const render_structure = async (doctype) => {
			if (!doctype) {
				frm.fields_dict.links.$wrapper.html(
					`<p style="color: #777">No doctype selected.</p>`
					
				);
				return;
			}

			frm.fields_dict.links.$wrapper.html(
				`<p style="color: #777">Loading structure for <b>${doctype}</b>…</p>`
			);

			try {
				const meta = await frappe.db.get_doc("DocType", doctype);
				const fields = meta.fields || [];

				// Only Link fields for main doc
				const link_fields = fields.filter((f) => f.fieldtype === "Link");

				let html = `<h4 style="margin-top:0">Link fields in <b>${doctype}</b></h4>`;
				if (link_fields.length === 0) {
					html += `<p style="color:#666">No Link fields found on <b>${doctype}</b>.</p>`;
				} else {
					html += `<ul style="margin:0 0 10px 18px">`;
					for (let f of link_fields) {
						html += `<li><b>${f.fieldname}</b> — ${
							f.label || ""
						} <span style="color:#888">(${
							f.options || "Link to " + (f.options || "")
						})</span></li>`;
					}
					html += `</ul>`;
				}

				// Child tables: for each table show only its Link fields
				const child_tables = fields.filter((df) => df.fieldtype === "Table");
				if (child_tables.length) {
					html += `<hr style="margin:8px 0"/><h5 style="margin:6px 0">Child Tables</h5>`;
					for (let child of child_tables) {
						html += `<div style="margin-top:10px; padding:10px; background:#fbfbfb; border:1px solid #eee; border-radius:6px;">
                                <h6 style="margin:0 0 8px 0">Child Table: <b>${child.options}</b> — field <code>${child.fieldname}</code></h6>`;

						try {
							const child_meta = await frappe.db.get_doc("DocType", child.options);
							const child_fields = child_meta.fields || [];
							const child_link_fields = child_fields.filter(
								(cf) => cf.fieldtype === "Link"
							);

							if (child_link_fields.length === 0) {
								html += `<p style="color:#666; margin:0 0 6px 0">No Link fields in child table <b>${child.options}</b>.</p>`;
							} else {
								html += `<ul style="margin:0 0 6px 18px">`;
								for (let cf of child_link_fields) {
									html += `<li><b>${cf.fieldname}</b> — ${
										cf.label || ""
									} <span style="color:#888">(${cf.options || ""})</span></li>`;
								}
								html += `</ul>`;
							}
						} catch (err) {
							// child doctype missing or inaccessible
							html += `<p style="color:red; margin:0">Error loading child DocType <b>${child.options}</b></p>`;
						}

						html += `</div>`;
					}
				}

				frm.fields_dict.links.$wrapper.html(html);
			} catch (err) {
				frm.fields_dict.links.$wrapper.html(
					`<p style="color:red">Failed to load structure for <b>${doctype}</b>. Check permissions or DocType name.</p>`
				);
				console.error(err);
			}
		};

		// Button: manual render (keeps old behaviour)
		if (frm.doc.doctype_list) {
			frm.add_custom_button("Show Field Structure", function () {
				render_structure(frm.doc.doctype_list);
			});
		}

		// Also show a sync button (keeps your previous sync UI)
		if (frm.doc.doctype_list) {
			frm.add_custom_button("Sync Records to Target Site", async function () {
				frappe.prompt(
					[
						{
							fieldname: "target_url",
							label: "Target Site URL",
							fieldtype: "Data",
							reqd: 1,
						},
						{ fieldname: "api_key", label: "API Key", fieldtype: "Data", reqd: 1 },
						{
							fieldname: "api_secret",
							label: "API Secret",
							fieldtype: "Password",
							reqd: 1,
						},
					],
					async (values) => {
						frappe.call({
							method: "siteverse.siteverse.doctype.data_sync.data_sync.sync_selected_doctype",
							args: {
								doctype: frm.doc.doctype_list,
								target_url: values.target_url,
								api_key: values.api_key,
								api_secret: values.api_secret,
							},
							freeze: true,
							freeze_message: "Syncing records...",
							callback: (r) => {
								if (r.message) {
									frappe.msgprint(r.message);
								}
							},
						});
					}
				);
			});
		}

		// Auto-render on refresh so HTML persists
		if (frm.doc.doctype_list) {
			// Small timeout to allow form fields to render before placing HTML
			setTimeout(() => render_structure(frm.doc.doctype_list), 200);
		}

		// When user changes the doctype_list, re-render immediately
		frm.fields_dict.doctype_list &&
		frm.fields_dict.doctype_list.input &&
		frm.fields_dict.doctype_list.input.onchange
			? (frm.fields_dict.doctype_list.input.onchange = function () {
					render_structure(frm.doc.doctype_list);
			  })
			: null;
		// if (frm.doc.doctype_list) {
		// 	frm.add_custom_button("Show Field Structure", async function () {
		// 		const doctype = frm.doc.doctype_list;

		// 		// Fetch DocType metadata
		// 		const meta = await frappe.db.get_doc("DocType", doctype);
		// 		const fields = meta.fields || [];

		// 		let html = `<h4>Fields in <b>${doctype}</b></h4>`;
		// 		html += `<table class="table table-bordered table-sm">
		//             <thead>
		//                 <tr>
		//                     <th>#</th>
		//                     <th>Label</th>
		//                     <th>Fieldname</th>
		//                     <th>Fieldtype</th>
		//                     <th>Options (if applicable)</th>
		//                 </tr>
		//             </thead>
		//             <tbody>`;

		// 		let i = 1;
		// 		for (let f of fields) {
		// 			html += `
		//                 <tr>
		//                     <td>${i++}</td>
		//                     <td>${f.label || ""}</td>
		//                     <td>${f.fieldname || ""}</td>
		//                     <td>${f.fieldtype}</td>
		//                     <td>${f.options || ""}</td>
		//                 </tr>`;
		// 		}

		// 		html += `</tbody></table>`;

		// 		// Now show child tables (if any)
		// 		const child_tables = fields.filter((df) => df.fieldtype === "Table");
		// 		if (child_tables.length) {
		// 			html += `<hr/><h5>Child Tables</h5>`;

		// 			for (let child of child_tables) {
		// 				try {
		// 					const child_meta = await frappe.db.get_doc("DocType", child.options);
		// 					html += `<div style="margin-top:15px; padding:10px; background:#f9f9f9; border-radius:6px;">
		//                         <h6>Child Table: ${child.options}</h6>
		//                         <table class="table table-bordered table-sm">
		//                             <thead>
		//                                 <tr>
		//                                     <th>#</th>
		//                                     <th>Label</th>
		//                                     <th>Fieldname</th>
		//                                     <th>Fieldtype</th>
		//                                     <th>Options (if applicable)</th>
		//                                 </tr>
		//                             </thead>
		//                             <tbody>`;
		// 					let j = 1;
		// 					for (let cf of child_meta.fields) {
		// 						html += `
		//                             <tr>
		//                                 <td>${j++}</td>
		//                                 <td>${cf.label || ""}</td>
		//                                 <td>${cf.fieldname || ""}</td>
		//                                 <td>${cf.fieldtype}</td>
		//                                 <td>${cf.options || ""}</td>
		//                             </tr>`;
		// 					}
		// 					html += `</tbody></table></div>`;
		// 				} catch (e) {
		// 					html += `<p style="color:red;">Error loading child DocType: ${child.options}</p>`;
		// 				}
		// 			}
		// 		}

		// 		// Show in custom HTML field (named "links")
		// 		frm.fields_dict.links.$wrapper.html(html);
		// 	});
		// }
	},
});
