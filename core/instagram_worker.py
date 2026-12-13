import json
import os
import random
import re
import time
from datetime import datetime
from playwright.sync_api import sync_playwright
from core.pr_social import PRSocialCore, CDP_URL, BASE_DIR

EXEC_LOG_FILE = os.path.join(BASE_DIR, "data", "execution_log.json")


class InstagramWorker:
    def __init__(self, delay_min: int = 8, delay_max: int = 14):
        self.pr_core = PRSocialCore()
        self.delay_min = max(4, delay_min)
        self.delay_max = max(self.delay_min, delay_max)
        os.makedirs(os.path.dirname(EXEC_LOG_FILE), exist_ok=True)

    def _append_log(self, level: str, badge: str, title: str, detail: str, payout_usd: float = 0.0):
        entry = {
            "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "level": level,
            "badge": badge,
            "title": title,
            "detail": detail,
            "payout_usd": payout_usd,
        }
        logs = []
        if os.path.exists(EXEC_LOG_FILE):
            try:
                logs = json.load(open(EXEC_LOG_FILE, "r", encoding="utf-8"))
            except Exception:
                logs = []
        logs.insert(0, entry)
        with open(EXEC_LOG_FILE, "w", encoding="utf-8") as f:
            json.dump(logs[:300], f, indent=2, ensure_ascii=False)
        print(f"[{entry['time'][11:]}] [{badge}] {title} — {detail}")

    @staticmethod
    def _is_instagram_logged_in(context) -> bool:
        cookies = context.cookies()
        return any(
            "instagram.com" in c.get("domain", "") and c.get("name") == "sessionid" and bool(c.get("value"))
            for c in cookies
        )

    def check_sessions(self) -> dict:
        """Memastikan PR.social dan Instagram sama-sama sudah login di Chrome aktif."""
        self.pr_core._ensure_real_chrome()
        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(CDP_URL)
            try:
                context = browser.contexts[0]
                ig_ok = self._is_instagram_logged_in(context)
                pr_page = self.pr_core._get_pr_page(context, "https://pr.social/tasks")
                pr_ok = "/login" not in pr_page.url.lower()
                return {
                    "pr_logged_in": pr_ok,
                    "ig_logged_in": ig_ok,
                    "ready": pr_ok and ig_ok,
                }
            finally:
                try:
                    browser.close()
                except Exception:
                    pass

    @staticmethod
    def _execute_ig_action(ig_page, action: str) -> str:
        """Menunggu profil/postingan IG selesai dimuat lalu menekan Follow atau Like memakai smartClick."""
        try:
            ig_page.wait_for_selector("header, main, button, div[role='button']", timeout=10000)
        except Exception:
            pass

        return ig_page.evaluate(
            """async (actionType) => {
                const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

                function isVisible(el) {
                    if (!el) return false;
                    const s = window.getComputedStyle(el);
                    if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }

                function smartClick(el) {
                    if (!el) return;
                    el.scrollIntoView({ block: 'center', behavior: 'instant' });
                    const opts = { bubbles: true, cancelable: true, view: window };
                    el.dispatchEvent(new PointerEvent('pointerdown', opts));
                    el.dispatchEvent(new MouseEvent('mousedown', opts));
                    el.dispatchEvent(new PointerEvent('pointerup', opts));
                    el.dispatchEvent(new MouseEvent('mouseup', opts));
                    el.click();
                }

                for (let i = 0; i < 18; i++) {
                    await sleep(900);
                    const bodyLow = (document.body.innerText || '').toLowerCase();
                    if (bodyLow.includes("sorry, this page isn't available") || bodyLow.includes("halaman ini tidak tersedia")) {
                        return 'unavailable';
                    }

                    const url = window.location.href;
                    const isPost = /\\/(p|reel|tv)\\//i.test(url) || actionType.toLowerCase() === 'like';

                    if (isPost) {
                        const unlikeSvg = document.querySelector('svg[aria-label="Unlike"], svg[aria-label="Batal Suka"]');
                        if (unlikeSvg && isVisible(unlikeSvg)) return 'already';

                        const likeSvg = document.querySelector('svg[aria-label="Like"], svg[aria-label="Suka"]');
                        if (likeSvg && isVisible(likeSvg)) {
                            smartClick(likeSvg.closest('button, [role="button"]') || likeSvg);
                            await sleep(1600);
                            return 'clicked';
                        }
                    } else {
                        const nodes = Array.from(document.querySelectorAll('button, div[role="button"], span[role="button"]'));
                        const already = nodes.find((el) => isVisible(el) && /^(Following|Requested|Mengikuti|Diminta)$/i.test((el.innerText || '').trim()));
                        if (already) return 'already';

                        const followBtn = nodes.find((el) => isVisible(el) && /^(Follow|Ikuti|Follow Back|Ikuti Balik)$/i.test((el.innerText || '').trim()));
                        if (followBtn) {
                            smartClick(followBtn);
                            await sleep(1800);
                            return 'clicked';
                        }
                    }
                }
                return 'not_found';
            }""",
            action,
        )

    @staticmethod
    def _verify_and_advance_pr(pr_page) -> str:
        """Menekan 'Periksa follow/suka saya', menangani server sibuk, lalu klik 'Tugas berikutnya'."""
        return pr_page.evaluate(
            """async () => {
                const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

                function isVisible(el) {
                    if (!el) return false;
                    const s = window.getComputedStyle(el);
                    if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                }

                function normalizeText(el) {
                    return (el.innerText || el.textContent || '').replace(/[\\u00A0\\u202F]/g, ' ').replace(/\\s+/g, ' ').trim();
                }

                function smartClick(el) {
                    if (!el) return;
                    el.scrollIntoView({ block: 'center', behavior: 'instant' });
                    const opts = { bubbles: true, cancelable: true, view: window };
                    el.dispatchEvent(new PointerEvent('pointerdown', opts));
                    el.dispatchEvent(new MouseEvent('mousedown', opts));
                    el.dispatchEvent(new PointerEvent('pointerup', opts));
                    el.dispatchEvent(new MouseEvent('mouseup', opts));
                    el.click();
                }

                function findClickable(patterns) {
                    const nodes = document.querySelectorAll('button, a, div[role="button"], span[role="button"], button span, button div');
                    for (const pat of patterns) {
                        for (const el of nodes) {
                            if (!isVisible(el)) continue;
                            const txt = normalizeText(el);
                            if (!txt || txt.length > 65) continue;
                            if (pat.test(txt)) return el.closest('button, a, [role="button"]') || el;
                        }
                    }
                    return null;
                }

                const verifyBtn = findClickable([
                    /Periksa follow saya/i,
                    /Periksa follower saya/i,
                    /Periksa suka saya/i,
                    /Periksa like saya/i,
                    /Periksa tugas saya/i,
                    /^Periksa$/i,
                    /^Verify$/i
                ]);

                if (verifyBtn) {
                    smartClick(verifyBtn);
                }

                for (let i = 0; i < 10; i++) {
                    await sleep(900);
                    const bodyText = document.body.innerText || '';

                    if (/semua slot sudah terisi|slot terakhir baru saja/i.test(bodyText)) {
                        const nextBtn = findClickable([/Tugas berikutnya/i, /Next task/i]);
                        if (nextBtn) smartClick(nextBtn);
                        return 'slot_full';
                    }

                    if (/sistem pemeriksaan sedang sibuk|coba beberapa saat lagi/i.test(bodyText)) {
                        await sleep(1800);
                        const retryBtn = findClickable([/Periksa lagi/i, /Check again/i]);
                        if (retryBtn) smartClick(retryBtn);
                        continue;
                    }

                    const doneNext = findClickable([/Tugas berikutnya/i, /Next task/i]);
                    if (doneNext) {
                        smartClick(doneNext);
                        await sleep(800);
                        return 'verified';
                    }
                }
                return verifyBtn ? 'submitted' : 'no_verify_btn';
            }"""
        )

    def run_batch(self, limit: int = 3, task_type: str = "", sort_by: str = "highest") -> dict:
        """Menjalankan batch tugas Instagram dari PR.social sampai tahap 'Periksa' & 'Tugas berikutnya'."""
        status = self.check_sessions()
        if not status["pr_logged_in"]:
            self._append_log("ER", "LOCKED", "PR.social belum login", "Jalankan: python main.py login")
            return {"ok": False, "error": "PR.social belum login"}
        if not status["ig_logged_in"]:
            self._append_log("ER", "LOCKED", "Instagram belum login", "Buka instagram.com di jendela Chrome tersebut dan login dulu.")
            return {"ok": False, "error": "Instagram belum login di Chrome"}

        self.pr_core._ensure_real_chrome()
        done_count = 0
        total_earned = 0.0
        skipped_users = set()

        with sync_playwright() as pw:
            browser = pw.chromium.connect_over_cdp(CDP_URL)
            try:
                context = browser.contexts[0]
                pr_page = self.pr_core._get_pr_page(context, "https://pr.social/tasks")
                pr_page.bring_to_front()

                pr_page.goto("https://pr.social/tasks", wait_until="domcontentloaded", timeout=0)
                pr_page.wait_for_timeout(2500)
                self.pr_core._apply_native_filters(
                    pr_page,
                    platform_filter="instagram",
                    task_type=task_type,
                    sort_by=sort_by,
                )

                for step in range(1, limit + 1):
                    # Tutup sisa tab Instagram sebelum memulai step baru
                    for p in list(context.pages):
                        if "instagram.com" in p.url.lower():
                            try:
                                p.close()
                            except Exception:
                                pass

                    prep = pr_page.evaluate(
                        """async ({ wantedType, skippedUsers }) => {
                            const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

                            function isVisible(el) {
                                if (!el) return false;
                                const s = window.getComputedStyle(el);
                                if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
                                const r = el.getBoundingClientRect();
                                return r.width > 0 && r.height > 0;
                            }

                            function normalizeText(el) {
                                return (el.innerText || el.textContent || '').replace(/[\\u00A0\\u202F]/g, ' ').replace(/\\s+/g, ' ').trim();
                            }

                            function smartClick(el) {
                                if (!el) return;
                                el.scrollIntoView({ block: 'center', behavior: 'instant' });
                                const opts = { bubbles: true, cancelable: true, view: window };
                                el.dispatchEvent(new PointerEvent('pointerdown', opts));
                                el.dispatchEvent(new MouseEvent('mousedown', opts));
                                el.dispatchEvent(new PointerEvent('pointerup', opts));
                                el.dispatchEvent(new MouseEvent('mouseup', opts));
                                el.click();
                            }

                            function findStartBtn() {
                                const nodes = document.querySelectorAll('button, a, div[role="button"], span[role="button"], button span');
                                for (const el of nodes) {
                                    if (!isVisible(el)) continue;
                                    const txt = normalizeText(el);
                                    if (/^(Mulai|Start)(\\b|\\s|·|$)/i.test(txt) && txt.length < 40) {
                                        return el.closest('button, a, [role="button"]') || el;
                                    }
                                }
                                return null;
                            }

                            function findIgLink() {
                                const links = Array.from(document.querySelectorAll('a[href]')).filter(
                                    (a) => isVisible(a) && /instagram\\.com\\//i.test(a.href)
                                );
                                return links.length ? links[0].href : '';
                            }

                            // Cek jika sudah ada tugas Instagram yang sedang terbuka/dikerjakan
                            let targetUrl = findIgLink();
                            if (targetUrl) {
                                const userMatch = targetUrl.match(/instagram\\.com\\/([A-Za-z0-9._]+)/i);
                                const uname = userMatch ? userMatch[1].toLowerCase() : '';
                                const activeHeader = document.querySelector('h1, h2, h3, [role="dialog"]');
                                const activeTxt = activeHeader ? normalizeText(activeHeader) : `Ikuti di Instagram @${uname}`;
                                const isLike = /\\b(suka|like)\\b/i.test(activeTxt) || /\\/(p|reel|tv)\\//i.test(targetUrl);
                                return {
                                    found: true,
                                    summary: activeTxt.slice(0, 90),
                                    payoutText: '',
                                    username: uname,
                                    action: isLike ? 'Like' : 'Follow',
                                    targetUrl
                                };
                            }

                            // Pilih kartu tugas Instagram pertama dari daftar
                            const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                            let node;
                            const seen = new Set();
                            let chosenBox = null;
                            let summary = '';
                            let action = wantedType === 'like' ? 'Like' : 'Follow';

                            while ((node = walker.nextNode())) {
                                if (!/tersisa|remaining/i.test(node.nodeValue || '')) continue;
                                let box = node.parentElement;
                                for (let i = 0; i < 7 && box && box.parentElement; i++) {
                                    const t = normalizeText(box);
                                    if (t.includes('$') && /ikuti|follow|suka|like|komentar|comment/i.test(t) && t.length <= 340) break;
                                    box = box.parentElement;
                                }
                                if (!box || seen.has(box)) continue;
                                seen.add(box);

                                const text = normalizeText(box);
                                const uMatch = text.match(/@([A-Za-z0-9._]+)/);
                                const uname = uMatch ? uMatch[1].toLowerCase() : text;
                                if (skippedUsers.includes(uname)) continue;

                                const svgs = Array.from(box.querySelectorAll('svg path'))
                                    .map((p) => (p.getAttribute('d') || '').toLowerCase()).join(' ');
                                const isIg = /instagram/i.test(text) || svgs.includes('m12 2.163') || svgs.includes('m16 11.37');
                                if (!isIg) continue;

                                const isFollow = /ikuti|follow/i.test(text);
                                const isLike = /suka|like/i.test(text);
                                if (wantedType === 'follow' && !isFollow) continue;
                                if (wantedType === 'like' && !isLike) continue;
                                if (!isFollow && !isLike) continue;

                                chosenBox = box;
                                summary = text;
                                action = isLike ? 'Like' : 'Follow';
                                break;
                            }

                            if (!chosenBox) return { found: false };

                            const uMatch = summary.match(/@([A-Za-z0-9._]+)/);
                            const username = uMatch ? uMatch[1].toLowerCase() : summary;

                            const clickTarget = chosenBox.querySelector('a[href], button, [role="button"]') || chosenBox;
                            smartClick(clickTarget);
                            await sleep(1000);

                            const startBtn = findStartBtn();
                            if (startBtn) {
                                smartClick(startBtn);
                                await sleep(1400);
                            }
                            targetUrl = findIgLink();

                            return { found: true, summary, payoutText: summary, username, action, targetUrl };
                        }""",
                        {"wantedType": task_type.lower().strip(), "skippedUsers": list(skipped_users)},
                    )

                    if not prep.get("found"):
                        self._append_log("SYS", "EMPTY", "Antrean task Instagram kosong", "Tidak ada task IG tersisa saat ini.")
                        break

                    summary = prep.get("summary") or "Task Instagram PR.social"
                    payout_text = prep.get("payoutText") or ""
                    username = prep.get("username") or summary
                    action = prep.get("action") or "Follow"
                    target_url = prep.get("targetUrl") or ""

                    m_usd = re.search(r"\$\s*(0\.\d+)", payout_text)
                    payout = float(m_usd.group(1)) if m_usd else 0.0
                    if not target_url and username and not username.startswith("ikuti") and action == "Follow":
                        target_url = f"https://www.instagram.com/{username}/"

                    # Tunggu hingga 4 detik jika 'Mulai' baru saja memicu pembukaan tab Instagram
                    ig_page = None
                    for _ in range(8):
                        ig_page = next((p for p in context.pages if "instagram.com" in p.url.lower()), None)
                        if ig_page is not None:
                            break
                        time.sleep(0.5)

                    if ig_page is None and target_url:
                        ig_page = context.new_page()
                        ig_page.goto(target_url, wait_until="domcontentloaded", timeout=0)

                    if ig_page is None:
                        skipped_users.add(username)
                        self._append_log("ER", "SKIP", "Link Instagram tidak ditemukan", summary[:80])
                        continue

                    ig_page.bring_to_front()
                    ig_result = self._execute_ig_action(ig_page, action)

                    try:
                        ig_page.close()
                    except Exception:
                        pass

                    pr_page.bring_to_front()
                    pr_page.wait_for_timeout(800)

                    if ig_result in ("clicked", "already"):
                        verify_status = self._verify_and_advance_pr(pr_page)
                        skipped_users.add(username)

                        if verify_status in ("verified", "submitted"):
                            done_count += 1
                            total_earned += payout
                            wait_s = random.randint(self.delay_min, self.delay_max)
                            self._append_log(
                                "OK",
                                "+1",
                                f"{action} IG ({ig_result}) | PR={verify_status}",
                                f"{summary[:60]} • Jeda {wait_s}s",
                                payout_usd=payout,
                            )
                            if step < limit:
                                time.sleep(wait_s)
                        else:
                            self._append_log("ER", "SKIP", f"PR.social: {verify_status}", summary[:75])
                            time.sleep(2)
                    else:
                        skipped_users.add(username)
                        self._append_log("ER", "SKIP", f"Status IG: {ig_result}", summary[:75])
                        pr_page.goto("https://pr.social/tasks", wait_until="domcontentloaded", timeout=0)
                        pr_page.wait_for_timeout(2000)
                        self.pr_core._apply_native_filters(pr_page, platform_filter="instagram", task_type=task_type, sort_by=sort_by)

                return {"ok": True, "completed": done_count, "earned_usd": round(total_earned, 4)}
            finally:
                try:
                    browser.close()
                except Exception:
                    pass