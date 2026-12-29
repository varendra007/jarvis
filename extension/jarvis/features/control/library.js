// What Chrome keeps: history, bookmarks and downloads.
(() => {
  const when = (milliseconds) => new Date(milliseconds).toISOString().slice(0, 16).replace("T", " ");

  async function history({ query = "", days = 30, limit = 25 }) {
    const found = await chrome.history.search({ text: query, startTime: Date.now() - days * 86400000,
                                                maxResults: Math.min(limit, 100) });
    return { pages: found.map((page) => ({ url: page.url, title: page.title, visited: when(page.lastVisitTime) })) };
  }

  async function bookmarks({ query = "", limit = 30 }) {
    const found = query ? await chrome.bookmarks.search(query) : await chrome.bookmarks.getRecent(limit);
    return { bookmarks: found.filter((item) => item.url).slice(0, limit)
      .map((item) => ({ id: item.id, title: item.title, url: item.url })) };
  }

  async function bookmark({ url, title, folder }) {
    let parentId;
    if (folder) {
      const same = (await chrome.bookmarks.search({ title: folder })).find((item) => !item.url);
      parentId = (same || await chrome.bookmarks.create({ title: folder })).id;
    }
    const made = await chrome.bookmarks.create({ parentId, url, title: title || url });
    return { id: made.id, title: made.title };
  }

  const entry = (item) => ({ id: item.id, path: item.filename, url: item.url, state: item.state,
                             bytes: item.fileSize, started: item.startTime.slice(0, 16).replace("T", " "),
                             exists: item.exists });

  async function downloads({ query = "", limit = 15 }) {
    const found = await chrome.downloads.search({ query: query ? [query] : [], orderBy: ["-startTime"], limit });
    return { downloads: found.map(entry) };
  }

  // Waits until a download has ended, or long enough to say it is still going.
  async function finished(id, seconds) {
    const until = Date.now() + seconds * 1000;
    for (;;) {
      const [item] = await chrome.downloads.search({ id });
      if (!item || item.state !== "in_progress" || Date.now() >= until) return item ? entry(item) : null;
      await new Promise((done) => setTimeout(done, 200));
    }
  }

  async function download({ url, seconds = 30 }) {
    const id = await chrome.downloads.download({ url });
    return finished(id, seconds);
  }

  async function remove({ what, id, url }) {
    if (what === "history") await chrome.history.deleteUrl({ url });
    else if (what === "bookmark") await chrome.bookmarks.remove(String(id));
    else if (what === "download") {
      await chrome.downloads.removeFile(Number(id)).catch(() => {});  // Already gone from the disk.
      await chrome.downloads.erase({ id: Number(id) });
    } else throw new Error(`Unknown thing to delete: ${what}`);
    return {};
  }

  self.jarvisLibrary = { history, bookmarks, bookmark, downloads, download, remove };
})();
