// Вставить в консоль DevTools ДО начала воспроизведения (или перезагрузить страницу,
// открыть консоль, вставить, затем нажать play) — страница с видео VK/Boosty/vkvideo.ru.
// Классифицирует запросы к CDN по реальному Content-Type ответа (не по номеру ct в URL —
// тот варьируется по сайту/кодеку и ничего не значит сам по себе).
// После проигрывания/перемотки вызвать vkDump() — выведет готовый [job]-блок для job.ini,
// при нескольких рендишенах видео/аудио — лучший (по полному размеру файла) и альтернативы.
(() => {
  const CDN_HOSTS = /(^|\.)(mycdn\.me|okcdn\.ru)$/i;
  const found = new Map(); // "id:kind:type" -> {url, site, kind, type, totalSize}

  const totalSizeFromContentRange = (header) => {
    const m = /\/(\d+)\s*$/.exec(header || "");
    return m ? Number(m[1]) : null;
  };

  const kindFromContentType = (contentType) => {
    if (!contentType) return null;
    if (contentType.startsWith("video/")) return "video";
    if (contentType.startsWith("audio/")) return "audio";
    return null;
  };

  const register = (rawUrl, contentType, contentRange) => {
    let u;
    try { u = new URL(rawUrl, location.href); } catch { return; }
    if (!CDN_HOSTS.test(u.hostname)) return;

    const site = /okcdn\.ru$/i.test(u.hostname) ? "boosty" : "vk";
    const id = u.searchParams.get("id") || "unknown";
    const kind = kindFromContentType(contentType);
    if (!kind) {
      console.log(`[vk-grab] ${site} id ${id}: неопознанный поток (ct=${u.searchParams.get("ct")}, ` +
                  `content-type=${contentType || "?"}): ${u.toString()}`);
      return;
    }

    const type = u.searchParams.get("type") || "0";
    const totalSize = totalSizeFromContentRange(contentRange);
    const key = `${id}:${kind}:${type}`;
    const prev = found.get(key);
    if (!prev || (totalSize ?? 0) > (prev.totalSize ?? 0)) {
      found.set(key, { url: u.toString(), site, kind, type, totalSize });
      console.log(`[vk-grab] ${site} ${kind} type=${type} (id ${id}) size=${totalSize ?? "?"}: ${u.toString()}`);
    }
  };

  const origFetch = window.fetch;
  window.fetch = function (input, init) {
    const url = typeof input === "string" ? input : input?.url;
    const promise = origFetch.apply(this, arguments);
    promise.then((resp) => {
      try { register(url, resp.headers.get("content-type"), resp.headers.get("content-range")); } catch {}
    }).catch(() => {});
    return promise;
  };

  const origOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.addEventListener("load", () => {
      try { register(url, this.getResponseHeader("Content-Type"), this.getResponseHeader("Content-Range")); } catch {}
    });
    return origOpen.call(this, method, url, ...rest);
  };

  window.vkDump = () => {
    const byId = new Map();
    for (const info of found.values()) {
      if (!byId.has(info.id)) byId.set(info.id, { site: info.site, video: [], audio: [] });
      byId.get(info.id)[info.kind].push(info);
    }
    const bySizeDesc = (a, b) => (b.totalSize ?? 0) - (a.totalSize ?? 0);
    for (const [id, data] of byId) {
      if (!data.video.length && !data.audio.length) continue;
      data.video.sort(bySizeDesc);
      data.audio.sort(bySizeDesc);
      console.log(`\n--- id ${id} (${data.site}) ---`);
      console.log("[job]");
      console.log(`site = ${data.site}`);
      if (data.video[0]) console.log(`video-url = ${data.video[0].url}`);
      if (data.audio[0]) console.log(`audio-url = ${data.audio[0].url}`);
      if (data.video.length > 1) {
        console.log("# другие рендишены видео (по убыванию размера файла):");
        for (const v of data.video.slice(1)) console.log(`# type=${v.type} size=${v.totalSize ?? "?"}: ${v.url}`);
      }
      if (data.audio.length > 1) {
        console.log("# другие варианты аудио:");
        for (const a of data.audio.slice(1)) console.log(`# type=${a.type} size=${a.totalSize ?? "?"}: ${a.url}`);
      }
    }
  };

  console.log("[vk-grab] готово (классификация по Content-Type/Content-Range ответа). " +
              "Запусти/перемотай видео, затем вызови vkDump() в консоли.");
})();
