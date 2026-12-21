// __APP_TITLE__ frontend — feed, profiles, follows, bookmarks, mentions.
import { api, boot, esc, errorText, refreshBell, setNav, toast } from '/shared.js';

const app = document.getElementById('app');
let profile = null; // enriched social profile (username, private, counts)
let view = 'feed';

function userLine(user) {
  return `<button class="btn btn-ghost btn-small" data-user="${user.user_id}">
      ${esc(user.display_name)}</button>
    <span class="muted">@${esc(user.username)}</span>
    ${user.private ? '<span class="badge badge-warn">private</span>' : ''}`;
}

function followButton(user) {
  if (user.is_self) return '';
  if (user.follow_status === 'following') {
    return `<button class="btn btn-ghost btn-small" data-unfollow="${user.user_id}">Following ✓</button>`;
  }
  if (user.follow_status === 'pending') {
    return `<button class="btn btn-ghost btn-small" data-unfollow="${user.user_id}">Requested — cancel</button>`;
  }
  return `<button class="btn btn-small" data-follow="${user.user_id}">${user.private ? 'Request to follow' : 'Follow'}</button>`;
}

function postCard(post) {
  return `<article class="card" data-post-card="${esc(post.id)}">
    <div class="row spread">
      <span>${userLine(post.author)}</span>
      <small class="muted">${esc(new Date(post.created_at).toLocaleString())}</small>
    </div>
    <p style="white-space:pre-wrap">${esc(post.content)}</p>
    <div class="row">
      <button class="btn btn-ghost btn-small" data-like="${esc(post.id)}">
        ${post.liked_by_me ? '❤️' : '🤍'} ${post.like_count}</button>
      <button class="btn btn-ghost btn-small" data-comments="${esc(post.id)}">
        💬 ${post.comment_count}</button>
      <button class="btn btn-ghost btn-small" data-bookmark="${esc(post.id)}">
        ${post.bookmarked_by_me ? '🔖 Saved' : '🔖 Save'}</button>
      ${post.is_mine ? `<button class="btn btn-ghost btn-small" data-delete-post="${esc(post.id)}">Delete</button>` : ''}
    </div>
    <div data-comment-area="${esc(post.id)}"></div>
  </article>`;
}

function bindPosts(reload) {
  app.querySelectorAll('[data-user]').forEach((btn) => {
    btn.addEventListener('click', () => showProfile(Number(btn.dataset.user)));
  });
  app.querySelectorAll('[data-like]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try { await api.post(`/api/posts/${btn.dataset.like}/like`, {}); reload(); }
      catch (error) { toast(errorText(error), true); }
    });
  });
  app.querySelectorAll('[data-bookmark]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        const { bookmarked } = await api.post(`/api/posts/${btn.dataset.bookmark}/bookmark`, {});
        toast(bookmarked ? 'Bookmarked' : 'Bookmark removed');
        reload();
      } catch (error) { toast(errorText(error), true); }
    });
  });
  app.querySelectorAll('[data-delete-post]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try { await api.delete(`/api/posts/${btn.dataset.deletePost}`); toast('Post deleted'); reload(); }
      catch (error) { toast(errorText(error), true); }
    });
  });
  app.querySelectorAll('[data-comments]').forEach((btn) => {
    btn.addEventListener('click', () => toggleComments(btn.dataset.comments, reload));
  });
  bindFollowButtons(reload);
}

function bindFollowButtons(reload) {
  app.querySelectorAll('[data-follow]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        const { follow_status: status } = await api.post(`/api/users/${btn.dataset.follow}/follow`, {});
        toast(status === 'pending' ? 'Follow request sent' : 'Following');
        reload();
      } catch (error) { toast(errorText(error), true); }
    });
  });
  app.querySelectorAll('[data-unfollow]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try { await api.delete(`/api/users/${btn.dataset.unfollow}/follow`); reload(); }
      catch (error) { toast(errorText(error), true); }
    });
  });
}

async function toggleComments(postId, reload) {
  const area = app.querySelector(`[data-comment-area="${CSS.escape(postId)}"]`);
  if (!area) return;
  if (area.innerHTML) { area.innerHTML = ''; return; }
  const { comments } = await api.get(`/api/posts/${postId}/comments`);
  area.innerHTML = `
    <div style="margin-top:.8rem">
      ${comments.map((c) => `<div class="row spread" style="align-items:flex-start">
        <p style="margin:.3rem 0"><strong>${esc(c.author.display_name)}</strong>
          <span class="muted">@${esc(c.author.username)}</span><br>${esc(c.content)}</p>
        ${c.is_mine ? `<button class="btn btn-ghost btn-small" data-delete-comment="${esc(c.id)}">Delete</button>` : ''}
      </div>`).join('') || '<p class="muted">No comments yet.</p>'}
      <form data-comment-form="${esc(postId)}" class="row">
        <input name="content" required maxlength="500" placeholder="Write a comment… (@username mentions work)" />
        <button class="btn btn-small" type="submit">Comment</button>
      </form>
    </div>`;
  area.querySelector('[data-comment-form]').addEventListener('submit', async (event) => {
    event.preventDefault();
    const content = new FormData(event.target).get('content');
    try {
      await api.post(`/api/posts/${postId}/comments`, { content });
      toast('Comment posted');
      reload();
    } catch (error) { toast(errorText(error), true); }
  });
  area.querySelectorAll('[data-delete-comment]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try { await api.delete(`/api/comments/${btn.dataset.deleteComment}`); reload(); }
      catch (error) { toast(errorText(error), true); }
    });
  });
}

async function showFeed() {
  view = 'feed';
  drawNav();
  const { posts } = await api.get('/api/feed?limit=50');
  app.innerHTML = `
    <h2>Home feed</h2>
    <form id="composer" class="card">
      <label class="field"><span>What's happening, @${esc(profile.username)}?</span>
        <textarea id="composer-text" required maxlength="500" rows="3"
          placeholder="Share something… mention people with @username"></textarea></label>
      <div class="row spread">
        <small class="muted"><span id="char-count">0</span>/500</small>
        <button class="btn" type="submit">Post</button>
      </div>
    </form>
    ${posts.map(postCard).join('') || '<p class="muted">Nothing here yet — follow people in Discover.</p>'}`;
  const textarea = document.getElementById('composer-text');
  textarea.addEventListener('input', () => {
    document.getElementById('char-count').textContent = String(textarea.value.length);
  });
  document.getElementById('composer').addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      await api.post('/api/posts', { content: textarea.value });
      toast('Posted');
      refreshBell();
      showFeed();
    } catch (error) { toast(errorText(error), true); }
  });
  bindPosts(showFeed);
}

async function showDiscover() {
  view = 'discover';
  drawNav();
  const query = document.getElementById('discover-q')?.value || '';
  const { users } = await api.get(`/api/discover?q=${encodeURIComponent(query)}`);
  app.innerHTML = `
    <h2>Discover people</h2>
    <div class="row" style="margin-bottom:1rem">
      <input id="discover-q" placeholder="Search username or name…" value="${esc(query)}" />
      <button id="discover-go" class="btn btn-ghost">Search</button>
    </div>
    <div class="grid">
      ${users.map((user) => `<article class="card">
        <p>${userLine(user)}</p>
        <p class="muted">${esc(user.bio || '')}</p>
        <p class="muted">${user.follower_count} followers · ${user.following_count} following</p>
        ${followButton(user)}
      </article>`).join('') || '<p class="muted">No people found.</p>'}
    </div>`;
  document.getElementById('discover-go').addEventListener('click', showDiscover);
  document.getElementById('discover-q').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') showDiscover();
  });
  app.querySelectorAll('[data-user]').forEach((btn) => {
    btn.addEventListener('click', () => showProfile(Number(btn.dataset.user)));
  });
  bindFollowButtons(showDiscover);
}

async function showProfile(userId) {
  const { user } = await api.get(`/api/users/${userId}`);
  const { posts, locked } = await api.get(`/api/users/${userId}/posts`);
  const reload = () => showProfile(userId);
  app.innerHTML = `
    <button id="back" class="btn btn-ghost btn-small">← Back</button>
    <section class="card">
      <div class="row spread">
        <h2 style="margin:0">${esc(user.display_name)} <span class="muted">@${esc(user.username)}</span>
          ${user.private ? '<span class="badge badge-warn">private</span>' : ''}</h2>
        <span class="row">${followButton(user)}
        ${user.is_self ? '' : `
          <button class="btn btn-ghost btn-small" data-mute="${user.user_id}">${user.muted_by_me ? 'Unmute' : 'Mute'}</button>
          <button class="btn btn-ghost btn-small" data-block="${user.user_id}">${user.blocked_by_me ? 'Unblock' : 'Block'}</button>`}
        </span>
      </div>
      <p>${esc(user.bio || '')}</p>
      <p class="muted">${user.follower_count} followers · ${user.following_count} following</p>
    </section>
    ${locked
      ? '<div class="card"><p>🔒 This account is private. Follow to see their posts once approved.</p></div>'
      : posts.map(postCard).join('') || '<p class="muted">No posts yet.</p>'}`;
  document.getElementById('back').addEventListener('click', showFeed);
  bindPosts(reload);
  app.querySelector('[data-mute]')?.addEventListener('click', async (event) => {
    try {
      if (user.muted_by_me) await api.delete(`/api/users/${userId}/mute`);
      else await api.post(`/api/users/${userId}/mute`, {});
      toast(user.muted_by_me ? 'Unmuted' : 'Muted — their posts leave your feed');
      reload();
    } catch (error) { toast(errorText(error), true); }
    event.preventDefault();
  });
  app.querySelector('[data-block]')?.addEventListener('click', async () => {
    try {
      if (user.blocked_by_me) { await api.delete(`/api/users/${userId}/block`); toast('Unblocked'); reload(); }
      else { await api.post(`/api/users/${userId}/block`, {}); toast('Blocked'); showDiscover(); }
    } catch (error) { toast(errorText(error), true); }
  });
}

async function showBookmarks() {
  view = 'bookmarks';
  drawNav();
  const { posts } = await api.get('/api/bookmarks');
  app.innerHTML = `<h2>Bookmarks</h2>
    ${posts.map(postCard).join('') || '<p class="muted">No bookmarks yet — save posts with 🔖.</p>'}`;
  bindPosts(showBookmarks);
}

async function showRequests() {
  view = 'requests';
  drawNav();
  const { requests } = await api.get('/api/follow-requests');
  app.innerHTML = `<h2>Follow requests</h2>
    ${profile.private ? '' : '<p class="muted">Your account is public, so people follow you instantly. Switch to private in Settings to approve followers.</p>'}
    ${requests.map(({ user }) => `<article class="card"><div class="row spread">
      <span>${userLine(user)}<br><span class="muted">${esc(user.bio || '')}</span></span>
      <span class="row">
        <button class="btn btn-small" data-approve="${user.user_id}">Approve</button>
        <button class="btn btn-ghost btn-small" data-reject="${user.user_id}">Reject</button>
      </span></div></article>`).join('') || '<p class="muted">No pending requests.</p>'}`;
  app.querySelectorAll('[data-approve]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try { await api.post(`/api/follow-requests/${btn.dataset.approve}/approve`, {}); toast('Approved'); showRequests(); }
      catch (error) { toast(errorText(error), true); }
    });
  });
  app.querySelectorAll('[data-reject]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try { await api.post(`/api/follow-requests/${btn.dataset.reject}/reject`, {}); showRequests(); }
      catch (error) { toast(errorText(error), true); }
    });
  });
  app.querySelectorAll('[data-user]').forEach((btn) => {
    btn.addEventListener('click', () => showProfile(Number(btn.dataset.user)));
  });
}

async function showSettings() {
  view = 'settings';
  drawNav();
  const [{ users: blocked }, { users: muted }] = await Promise.all([
    api.get('/api/blocks'), api.get('/api/mutes'),
  ]);
  const list = (users, action, label) => users.length
    ? users.map((u) => `<div class="row spread"><span>${userLine(u)}</span>
        <button class="btn btn-ghost btn-small" data-${action}="${u.user_id}">${label}</button></div>`).join('')
    : '<p class="muted">None.</p>';
  app.innerHTML = `
    <h2>Settings</h2>
    <form id="settings-form" class="card">
      <label class="field"><span>Username</span>
        <input name="username" required minlength="2" maxlength="30" value="${esc(profile.username)}" /></label>
      <label class="field"><span>Display name</span>
        <input name="display_name" required maxlength="80" value="${esc(profile.display_name)}" /></label>
      <label class="field"><span>Bio</span>
        <textarea name="bio" maxlength="300" rows="3">${esc(profile.bio || '')}</textarea></label>
      <label class="field"><span>Private account (approve followers)</span>
        <input type="checkbox" name="private" ${profile.private ? 'checked' : ''} style="width:auto" /></label>
      <button class="btn" type="submit">Save settings</button>
    </form>
    <section class="card"><h3>Blocked</h3>${list(blocked, 'unblock', 'Unblock')}</section>
    <section class="card"><h3>Muted</h3>${list(muted, 'unmute', 'Unmute')}</section>`;
  document.getElementById('settings-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    try {
      const data = await api.patch('/api/social/profile', {
        username: form.get('username'),
        display_name: form.get('display_name'),
        bio: form.get('bio'),
        private: form.get('private') === 'on',
      });
      profile = data.profile;
      toast('Settings saved');
      showSettings();
    } catch (error) { toast(errorText(error), true); }
  });
  app.querySelectorAll('[data-unblock]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      await api.delete(`/api/users/${btn.dataset.unblock}/block`);
      showSettings();
    });
  });
  app.querySelectorAll('[data-unmute]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      await api.delete(`/api/users/${btn.dataset.unmute}/mute`);
      showSettings();
    });
  });
  app.querySelectorAll('[data-user]').forEach((btn) => {
    btn.addEventListener('click', () => showProfile(Number(btn.dataset.user)));
  });
}

function drawNav() {
  setNav(
    [
      { id: 'feed', label: 'Feed' },
      { id: 'discover', label: 'Discover' },
      { id: 'bookmarks', label: 'Bookmarks' },
      { id: 'requests', label: 'Requests' },
      { id: 'settings', label: 'Settings' },
    ],
    view,
    (id) => ({ feed: showFeed, discover: showDiscover, bookmarks: showBookmarks, requests: showRequests, settings: showSettings })[id](),
  );
}

boot({
  hero: `
    <h1>Your people, <span class="gradient-text">your feed</span></h1>
    <p class="muted">Follow friends, post updates, like and comment, bookmark
      for later — with private accounts, blocks and @mention notifications,
      powered by spanstack-social.</p>
    <p class="muted">Demo: <code>demo@demo.local</code> / <code>sara@demo.local</code> /
      <code>omar@demo.local</code> with password <code>demo-password-123</code>
      (seed with <code>SPANSTACK_SEED_DEMO=1</code>).</p>`,
  render: async () => {
    profile = (await api.get('/api/social/me')).profile;
    await showFeed();
  },
  renderGuest: async (showAuth) => {
    let counts = '';
    try {
      const discovery = await api.get('/api/discovery', { auth: false });
      counts = `<p><span class="stat">${discovery.users}</span> members ·
        <span class="stat">${discovery.posts}</span> posts and counting.</p>`;
    } catch { /* landing still renders without counts */ }
    app.innerHTML = `
      <section class="hero" style="text-align:center;padding:3rem 0">
        <h1>Your people, <span class="gradient-text">your feed</span></h1>
        <p class="muted">Posts, follows, likes, comments and bookmarks —
          private accounts and blocks included. Feeds and profiles are
          members-only; guests just see this landing page.</p>
        ${counts}
        <button id="guest-login" class="btn">Log in or register</button>
        <p class="muted">Demo: <code>demo@demo.local</code> / <code>demo-password-123</code>
          (seed with <code>SPANSTACK_SEED_DEMO=1</code>)</p>
      </section>`;
    document.getElementById('guest-login').addEventListener('click', showAuth);
  },
});
