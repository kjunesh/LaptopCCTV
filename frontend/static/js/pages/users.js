/* Administrator user management. */

function byId(id) {
  return document.getElementById(id);
}

function roleBadge(role) {
  return role === "admin"
    ? '<span class="badge-soft info"><i class="bi bi-shield-check"></i>Administrator</span>'
    : '<span class="badge-soft muted"><i class="bi bi-eye"></i>Viewer</span>';
}

function showError(element, message) {
  if (!element) return;
  element.textContent = message;
  element.classList.remove("d-none");
}

function hideError(element) {
  element?.classList.add("d-none");
}

export async function init(ctx) {
  const content = byId("pageContent");
  content.innerHTML = `
    <section class="page-head">
      <div>
        <h2>User management</h2>
        <p>Control who can view the camera and administer the server.</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost" type="button" id="usersRefresh"><i class="bi bi-arrow-clockwise me-2"></i>Refresh</button>
        <button class="btn btn-primary" type="button" id="addUserBtn"><i class="bi bi-person-plus me-2"></i>Add user</button>
      </div>
    </section>

    <div class="stat-grid mb-3">
      <div class="stat-card"><div class="stat-icon"><i class="bi bi-people"></i></div><div class="stat-label">Accounts</div><div class="stat-value" id="userTotal">—</div><div class="stat-sub">total users</div></div>
      <div class="stat-card"><div class="stat-icon info"><i class="bi bi-shield-check"></i></div><div class="stat-label">Administrators</div><div class="stat-value" id="userAdmins">—</div><div class="stat-sub">full access</div></div>
      <div class="stat-card"><div class="stat-icon warning"><i class="bi bi-person-check"></i></div><div class="stat-label">Active</div><div class="stat-value" id="userActive">—</div><div class="stat-sub">can sign in</div></div>
      <div class="stat-card"><div class="stat-icon danger"><i class="bi bi-person-dash"></i></div><div class="stat-label">Disabled</div><div class="stat-value" id="userDisabled">—</div><div class="stat-sub">sign-in blocked</div></div>
    </div>

    <div class="table-panel">
      <div class="table-toolbar">
        <div class="filter-field grow">
          <label class="form-label" for="userSearch">Search</label>
          <input class="form-control" id="userSearch" placeholder="Filter by username or role…" autocomplete="off">
        </div>
        <div class="ms-auto small text-muted-soft align-self-center" id="userCount"></div>
      </div>
      <div id="usersBody">
        <div class="empty-state"><div class="spinner-border text-primary" role="status"></div><p class="mt-3">Loading users…</p></div>
      </div>
    </div>

    <div class="modal fade" id="userCreateModal" tabindex="-1" aria-hidden="true">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <form id="userCreateForm" novalidate>
            <div class="modal-header">
              <h2 class="modal-title fs-5">Add user</h2>
              <button class="btn-close" type="button" data-bs-dismiss="modal" aria-label="Close"></button>
            </div>
            <div class="modal-body vstack gap-3">
              <div id="userCreateAlert" class="alert alert-danger py-2 d-none"></div>
              <div>
                <label class="form-label" for="createUsername">Username</label>
                <input class="form-control" id="createUsername" autocomplete="off" maxlength="64" required>
                <div class="form-text">Letters, numbers, dots, underscores and dashes.</div>
              </div>
              <div>
                <label class="form-label" for="createRole">Role</label>
                <select class="form-select" id="createRole">
                  <option value="viewer">Viewer — live view, recordings and events</option>
                  <option value="admin">Administrator — full access</option>
                </select>
              </div>
              <div class="row g-3">
                <div class="col-sm-6">
                  <label class="form-label" for="createPassword">Password</label>
                  <input class="form-control" id="createPassword" type="password" autocomplete="new-password" maxlength="128" required>
                </div>
                <div class="col-sm-6">
                  <label class="form-label" for="createConfirm">Confirm</label>
                  <input class="form-control" id="createConfirm" type="password" autocomplete="new-password" maxlength="128" required>
                </div>
              </div>
              <div class="form-text">At least 10 characters with a letter and a number. Never contains the username.</div>
            </div>
            <div class="modal-footer">
              <button class="btn btn-ghost" type="button" data-bs-dismiss="modal">Cancel</button>
              <button class="btn btn-primary" type="submit" id="createUserSubmit">Create user</button>
            </div>
          </form>
        </div>
      </div>
    </div>

    <div class="modal fade" id="userEditModal" tabindex="-1" aria-hidden="true">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <form id="userEditForm" novalidate>
            <div class="modal-header">
              <h2 class="modal-title fs-5">Edit user</h2>
              <button class="btn-close" type="button" data-bs-dismiss="modal" aria-label="Close"></button>
            </div>
            <div class="modal-body vstack gap-3">
              <div id="userEditAlert" class="alert alert-danger py-2 d-none"></div>
              <div class="readonly-item">
                <div class="label">Username</div>
                <div class="value fw-semibold" id="editUsername">—</div>
              </div>
              <div>
                <label class="form-label" for="editRole">Role</label>
                <select class="form-select" id="editRole">
                  <option value="viewer">Viewer</option>
                  <option value="admin">Administrator</option>
                </select>
              </div>
              <div class="form-check form-switch">
                <input class="form-check-input" type="checkbox" role="switch" id="editActive">
                <label class="form-check-label" for="editActive">Account can sign in</label>
              </div>
              <div class="hint-box" id="editSelfHint" hidden><i class="bi bi-info-circle"></i><span>You cannot change your own role or disable your own account here.</span></div>
            </div>
            <div class="modal-footer">
              <button class="btn btn-ghost" type="button" data-bs-dismiss="modal">Cancel</button>
              <button class="btn btn-primary" type="submit" id="editUserSubmit">Save changes</button>
            </div>
          </form>
        </div>
      </div>
    </div>

    <div class="modal fade" id="userPasswordModal" tabindex="-1" aria-hidden="true">
      <div class="modal-dialog modal-dialog-centered">
        <div class="modal-content">
          <form id="userPasswordForm" novalidate>
            <div class="modal-header">
              <h2 class="modal-title fs-5">Reset password</h2>
              <button class="btn-close" type="button" data-bs-dismiss="modal" aria-label="Close"></button>
            </div>
            <div class="modal-body vstack gap-3">
              <div id="userPasswordAlert" class="alert alert-danger py-2 d-none"></div>
              <p class="mb-0 text-muted-soft small">Set a new password for <strong id="passwordUsername">—</strong>. Their other sessions will be signed out.</p>
              <div>
                <label class="form-label" for="resetPassword">New password</label>
                <input class="form-control" id="resetPassword" type="password" autocomplete="new-password" maxlength="128" required>
              </div>
              <div>
                <label class="form-label" for="resetConfirm">Confirm password</label>
                <input class="form-control" id="resetConfirm" type="password" autocomplete="new-password" maxlength="128" required>
              </div>
              <div class="form-text">At least 10 characters with a letter and a number.</div>
            </div>
            <div class="modal-footer">
              <button class="btn btn-ghost" type="button" data-bs-dismiss="modal">Cancel</button>
              <button class="btn btn-primary" type="submit" id="resetPasswordSubmit">Update password</button>
            </div>
          </form>
        </div>
      </div>
    </div>`;

  const body = byId("usersBody");
  let users = [];
  let editing = null;
  let resetting = null;

  const modals = {};
  function modalFor(id) {
    if (!window.bootstrap || !window.bootstrap.Modal) {
      ctx.toast("The interface is still loading. Please try again.", "warning");
      return null;
    }
    if (!modals[id]) modals[id] = new window.bootstrap.Modal(byId(id));
    return modals[id];
  }

  function updateStats() {
    const admins = users.filter((user) => user.role === "admin").length;
    const active = users.filter((user) => user.is_active).length;
    byId("userTotal").textContent = String(users.length);
    byId("userAdmins").textContent = String(admins);
    byId("userActive").textContent = String(active);
    byId("userDisabled").textContent = String(users.length - active);
    byId("userCount").textContent = `${users.length} account${users.length === 1 ? "" : "s"}`;
  }

  function rowHtml(user) {
    const self = user.id === ctx.user.id;
    return `<tr data-id="${user.id}">
      <td>
        <div class="d-flex align-items-center gap-2">
          <span class="avatar avatar-sm">${ctx.esc((user.username || "?")[0].toUpperCase())}</span>
          <div class="min-w-0">
            <div class="fw-semibold">${ctx.esc(user.username)}${self ? ' <span class="badge-soft info">you</span>' : ""}</div>
            <div class="text-muted-soft mono">ID ${user.id}</div>
          </div>
        </div>
      </td>
      <td>${roleBadge(user.role)}</td>
      <td>${user.is_active
        ? '<span class="badge-soft ok"><span class="status-dot status-dot-ok"></span>Active</span>'
        : '<span class="badge-soft danger"><span class="status-dot status-dot-danger"></span>Disabled</span>'}</td>
      <td>${ctx.esc(ctx.formatShortDate(user.created_at))}</td>
      <td>${user.last_login_at ? ctx.esc(ctx.timeAgo(user.last_login_at)) : '<span class="text-muted-soft">Never</span>'}</td>
      <td>
        <div class="row-actions">
          <button class="btn btn-ghost btn-sm" type="button" data-action="edit" title="Edit user"><i class="bi bi-pencil"></i></button>
          <button class="btn btn-ghost btn-sm" type="button" data-action="password" title="Reset password"><i class="bi bi-key"></i></button>
          <button class="btn btn-ghost btn-sm text-danger" type="button" data-action="delete" ${self ? "disabled" : ""} title="Delete user"><i class="bi bi-trash3"></i></button>
        </div>
      </td>
    </tr>`;
  }

  function render() {
    updateStats();
    const term = byId("userSearch").value.trim().toLowerCase();
    const filtered = term ? users.filter((user) => user.username.toLowerCase().includes(term) || user.role.includes(term)) : users;
    if (!filtered.length) {
      body.innerHTML = ctx.renderEmpty("bi-people", "No users match", term ? "Try a different search term." : "Add the first dashboard user to get started.");
      return;
    }
    body.innerHTML = `<div class="table-responsive">
      <table class="table table-hover align-middle">
        <thead><tr><th>User</th><th>Role</th><th>Status</th><th>Created</th><th>Last sign-in</th><th class="text-end">Actions</th></tr></thead>
        <tbody>${filtered.map(rowHtml).join("")}</tbody>
      </table>
    </div>`;
  }

  async function load() {
    try {
      const payload = await ctx.api("/api/users");
      users = payload.items || [];
      render();
    } catch (error) {
      body.innerHTML = `<div class="empty-state"><div class="empty-icon text-danger"><i class="bi bi-exclamation-octagon"></i></div><h3>Could not load users</h3><p>${ctx.esc(error.message)}</p></div>`;
    }
  }

  function openEdit(user) {
    editing = user;
    hideError(byId("userEditAlert"));
    byId("editUsername").textContent = user.username;
    byId("editRole").value = user.role;
    byId("editActive").checked = Boolean(user.is_active);
    const self = user.id === ctx.user.id;
    byId("editRole").disabled = self;
    byId("editActive").disabled = self;
    byId("editSelfHint").hidden = !self;
    modalFor("userEditModal")?.show();
  }

  function openPassword(user) {
    resetting = user;
    hideError(byId("userPasswordAlert"));
    byId("passwordUsername").textContent = user.username;
    byId("resetPassword").value = "";
    byId("resetConfirm").value = "";
    modalFor("userPasswordModal")?.show();
    setTimeout(() => byId("resetPassword").focus(), 250);
  }

  async function deleteUser(user) {
    const confirmed = await ctx.confirmDialog({
      title: "Delete user?",
      message: `The account "${user.username}" will be permanently removed and all its sessions revoked.`,
      confirmText: "Delete user",
      danger: true,
    });
    if (!confirmed) return;
    try {
      await ctx.api(`/api/users/${user.id}`, { method: "DELETE" });
      ctx.toast(`User "${user.username}" deleted.`, "success");
      load();
    } catch (error) {
      ctx.toast(error.message, "danger");
    }
  }

  body.addEventListener("click", (event) => {
    const button = event.target.closest("[data-action]");
    if (!button || button.disabled) return;
    const row = button.closest("tr[data-id]");
    const user = row ? users.find((entry) => entry.id === Number(row.dataset.id)) : null;
    if (!user) return;
    if (button.dataset.action === "edit") openEdit(user);
    else if (button.dataset.action === "password") openPassword(user);
    else if (button.dataset.action === "delete") deleteUser(user);
  });

  byId("userSearch").addEventListener("input", render);
  byId("usersRefresh").addEventListener("click", load);
  byId("addUserBtn").addEventListener("click", () => {
    byId("userCreateForm").reset();
    hideError(byId("userCreateAlert"));
    modalFor("userCreateModal")?.show();
    setTimeout(() => byId("createUsername").focus(), 250);
  });

  byId("userCreateForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    hideError(byId("userCreateAlert"));
    const username = byId("createUsername").value.trim();
    const password = byId("createPassword").value;
    const confirm = byId("createConfirm").value;
    if (!username) return showError(byId("userCreateAlert"), "Enter a username.");
    if (password.length < 10) return showError(byId("userCreateAlert"), "Password must be at least 10 characters.");
    if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) return showError(byId("userCreateAlert"), "Password must contain a letter and a number.");
    if (password !== confirm) return showError(byId("userCreateAlert"), "The passwords do not match.");
    const submit = byId("createUserSubmit");
    ctx.setBusy(submit, true, "Creating…");
    try {
      await ctx.api("/api/users", {
        method: "POST",
        body: { username, password, role: byId("createRole").value },
      });
      ctx.toast(`User "${username}" created.`, "success");
      modalFor("userCreateModal")?.hide();
      load();
    } catch (error) {
      showError(byId("userCreateAlert"), error.message);
    } finally {
      ctx.setBusy(submit, false);
    }
  });

  byId("userEditForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!editing) return;
    hideError(byId("userEditAlert"));
    const self = editing.id === ctx.user.id;
    const payload = self ? {} : { role: byId("editRole").value, is_active: byId("editActive").checked };
    if (!Object.keys(payload).length) {
      modalFor("userEditModal")?.hide();
      return;
    }
    const submit = byId("editUserSubmit");
    ctx.setBusy(submit, true, "Saving…");
    try {
      await ctx.api(`/api/users/${editing.id}`, { method: "PATCH", body: payload });
      ctx.toast(`User "${editing.username}" updated.`, "success");
      modalFor("userEditModal")?.hide();
      load();
    } catch (error) {
      showError(byId("userEditAlert"), error.message);
    } finally {
      ctx.setBusy(submit, false);
    }
  });

  byId("userPasswordForm").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!resetting) return;
    hideError(byId("userPasswordAlert"));
    const password = byId("resetPassword").value;
    const confirm = byId("resetConfirm").value;
    if (password.length < 10) return showError(byId("userPasswordAlert"), "Password must be at least 10 characters.");
    if (!/[A-Za-z]/.test(password) || !/\d/.test(password)) return showError(byId("userPasswordAlert"), "Password must contain a letter and a number.");
    if (password !== confirm) return showError(byId("userPasswordAlert"), "The passwords do not match.");
    const submit = byId("resetPasswordSubmit");
    ctx.setBusy(submit, true, "Updating…");
    try {
      await ctx.api(`/api/users/${resetting.id}/password`, { method: "POST", body: { password } });
      ctx.toast(`Password reset for "${resetting.username}".`, "success");
      modalFor("userPasswordModal")?.hide();
    } catch (error) {
      showError(byId("userPasswordAlert"), error.message);
    } finally {
      ctx.setBusy(submit, false);
    }
  });

  for (const modalId of ["userCreateModal", "userEditModal", "userPasswordModal"]) {
    byId(modalId).addEventListener("hidden.bs.modal", () => {
      const alertBox = byId(modalId === "userCreateModal" ? "userCreateAlert" : modalId === "userEditModal" ? "userEditAlert" : "userPasswordAlert");
      hideError(alertBox);
    });
  }

  load();
}
