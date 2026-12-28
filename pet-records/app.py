#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""宠物档案系统

零第三方依赖，直接运行：
    python3 app.py                  # http://127.0.0.1:8000
    python3 app.py 0.0.0.0 8000     # 手机连同一 wifi 访问

功能：客户、宠物档案、健康事件（疫苗/驱虫到期提醒）、体重曲线、相册。
"""

import base64
import html
import json
import mimetypes
import os
import re
import sqlite3
import sys
import traceback
import urllib.parse
import uuid
from datetime import date, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "pet.db")
SCHEMA_PATH = os.path.join(BASE_DIR, "schema.sql")
TPL_DIR = os.path.join(BASE_DIR, "templates")
STATIC_DIR = os.path.join(BASE_DIR, "static")
UPLOAD_DIR = os.path.join(STATIC_DIR, "uploads")

esc = html.escape


# --------------------------------------------------------------------------
# 数据库
# --------------------------------------------------------------------------
def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    with open(SCHEMA_PATH, encoding="utf-8") as f:
        schema = f.read()
    conn = get_db()
    conn.executescript(schema)
    conn.commit()
    conn.close()


# --------------------------------------------------------------------------
# 模板渲染（标准库没有模板引擎，这里用 ${占位符} 直接替换）
# --------------------------------------------------------------------------
_tpl_cache = {}


def _read_tpl(name):
    if name not in _tpl_cache:
        with open(os.path.join(TPL_DIR, name), encoding="utf-8") as f:
            _tpl_cache[name] = f.read()
    return _tpl_cache[name]


def fill(text, mapping):
    for key, value in mapping.items():
        text = text.replace("${" + key + "}", "" if value is None else str(value))
    return text


def render(page, **ctx):
    body = fill(_read_tpl(page), ctx)
    return fill(_read_tpl("base.html"), {"title": ctx.get("title", ""), "content": body})


# --------------------------------------------------------------------------
# 日期与状态
# --------------------------------------------------------------------------
def today_str():
    return date.today().isoformat()


def parse_date(value):
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        return None


def days_until(value):
    d = parse_date(value)
    if not d:
        return None
    return (d - date.today()).days


def human_days(n):
    if n is None:
        return ""
    if n < 0:
        return "已过期 %d 天" % abs(n)
    if n == 0:
        return "今天到期"
    return "还有 %d 天" % n


def status_tag(next_due):
    """到期状态标签：已过期 / 7 天内 / 30 天内 / 正常"""
    n = days_until(next_due)
    if n is None:
        return '<span class="tag">-</span>'
    if n < 0:
        return '<span class="tag tag-danger">%s</span>' % esc(human_days(n))
    if n <= 7:
        return '<span class="tag tag-warn">%s</span>' % esc(human_days(n))
    if n <= 30:
        return '<span class="tag tag-info">%s</span>' % esc(human_days(n))
    return '<span class="tag tag-ok">%s</span>' % esc(human_days(n))


def age_text(birthday):
    d = parse_date(birthday)
    if not d:
        return ""
    days = (date.today() - d).days
    if days < 0:
        return ""
    if days < 60:
        return "%d 天" % days
    months = days // 30
    if months < 24:
        return "%d 个月" % months
    return "%.1f 岁" % (days / 365.0)


# --------------------------------------------------------------------------
# 片段构造
# --------------------------------------------------------------------------
def thumb_html(row, name=""):
    keys = row.keys()
    url = (row["photo"] if "photo" in keys else row["url"]) or ""
    if url:
        return '<img src="%s" alt="">' % esc(url)
    label = name or (row["name"] if "name" in keys else "") or "?"
    return '<span class="thumb-empty">%s</span>' % esc(label[:1])


def pet_card_html(p):
    allergy = '<span class="tag tag-danger">过敏</span>' if p["allergy"] else ""
    care = '<span class="tag tag-warn">护注意</span>' if p["care_note"] else ""
    sub = " · ".join(x for x in [p["species"], p["breed"]] if x)
    return """
    <a class="pet-card" href="/pets/%d">
      <div class="pet-thumb">%s</div>
      <div class="pet-body">
        <div class="pet-name">%s %s%s</div>
        <div class="pet-sub">%s</div>
        <div class="pet-sub">%s</div>
      </div>
    </a>""" % (
        p["id"],
        thumb_html(p),
        esc(p["name"]),
        allergy,
        care,
        esc(sub or "未填品种"),
        esc(p["client_name"] or "未关联客户"),
    )


def client_options(selected_id):
    conn = get_db()
    rows = conn.execute("SELECT id, name, phone FROM clients ORDER BY name").fetchall()
    conn.close()
    out = ['<option value="">— 未关联 —</option>']
    for r in rows:
        sel = " selected" if str(r["id"]) == str(selected_id or "") else ""
        label = r["name"] + ("（%s）" % r["phone"] if r["phone"] else "")
        out.append('<option value="%d"%s>%s</option>' % (r["id"], sel, esc(label)))
    return "".join(out)


def event_row_html(e):
    cost = "¥%.0f" % e["cost"] if e["cost"] else "-"
    return """
      <tr>
        <td><span class="kind">%s</span></td>
        <td>%s</td>
        <td>%s</td>
        <td>%s</td>
        <td>%s</td>
        <td>%s</td>
        <td>%s</td>
        <td class="ops">
          <form method="post" action="/pets/%d/events/%d/delete" onsubmit="return confirm('删除这条记录？')">
            <button class="link-danger" type="submit">删除</button>
          </form>
        </td>
      </tr>""" % (
        esc(e["kind"]),
        esc(e["event_date"]),
        esc(e["item_name"] or "-"),
        status_tag(e["next_due"]),
        esc(e["clinic"] or "-"),
        cost,
        esc(e["note"] or ""),
        e["pet_id"],
        e["id"],
    )


def weight_row_html(w, pet_id):
    return """
      <tr>
        <td>%s</td>
        <td class="num">%.1f kg</td>
        <td>%s</td>
        <td>%s</td>
        <td class="ops">
          <form method="post" action="/pets/%d/weights/%d/delete" onsubmit="return confirm('删除这条体重记录？')">
            <button class="link-danger" type="submit">删除</button>
          </form>
        </td>
      </tr>""" % (
        esc(w["record_date"]),
        w["weight"],
        esc(w["source"] or ""),
        esc(w["recorder"] or ""),
        pet_id,
        w["id"],
    )


def weight_svg(rows):
    """手写 SVG 折线图，不依赖外部 JS。"""
    pts = sorted([(r["record_date"], float(r["weight"])) for r in rows], key=lambda x: x[0])
    if not pts:
        return '<p class="empty">还没有体重记录。添加一条，曲线就会出现在这里。</p>'
    if len(pts) == 1:
        return (
            '<p class="empty">目前只有一条记录（%s，%.1f kg）。'
            "再记几次就能看到走势。</p>" % (esc(pts[0][0]), pts[0][1])
        )

    W, H = 720, 240
    left, right, top, bottom = 52, 28, 22, 34
    pw, ph = W - left - right, H - top - bottom

    weights = [p[1] for p in pts]
    lo, hi = min(weights), max(weights)
    if hi - lo < 0.8:
        mid = (hi + lo) / 2
        lo, hi = mid - 0.6, mid + 0.6
    pad = (hi - lo) * 0.18
    lo, hi = lo - pad, hi + pad

    def x_of(i):
        return left + (pw * i / (len(pts) - 1))

    def y_of(v):
        return top + ph - (v - lo) / (hi - lo) * ph

    parts = ['<svg class="chart" viewBox="0 0 %d %d" role="img" aria-label="体重曲线">' % (W, H)]

    # 横向网格与刻度
    for i in range(4):
        v = lo + (hi - lo) * i / 3
        y = y_of(v)
        parts.append('<line class="grid" x1="%d" y1="%.1f" x2="%d" y2="%.1f"/>' % (left, y, W - right, y))
        parts.append('<text class="axis" x="%d" y="%.1f" text-anchor="end">%.1f</text>' % (left - 10, y + 4, v))

    # 折线
    d = " ".join("%s%.1f %.1f" % ("M" if i == 0 else "L", x_of(i), y_of(v)) for i, (_, v) in enumerate(pts))
    parts.append('<path class="wline" d="%s"/>' % d)

    # 数据点
    for i, (day, v) in enumerate(pts):
        parts.append(
            '<circle class="wdot" cx="%.1f" cy="%.1f" r="4"><title>%s · %.1f kg</title></circle>'
            % (x_of(i), y_of(v), esc(day), v)
        )

    # 最新值直接标注
    last_x, last_y, last_v = x_of(len(pts) - 1), y_of(pts[-1][1]), pts[-1][1]
    parts.append(
        '<text class="plabel" x="%.1f" y="%.1f" text-anchor="end">%.1f kg</text>'
        % (min(last_x, W - right - 4), last_y - 10, last_v)
    )

    # 日期标签，最多 5 个，避免重叠
    idx = list(range(len(pts))) if len(pts) <= 5 else sorted({0, len(pts) // 4, len(pts) // 2, len(pts) * 3 // 4, len(pts) - 1})
    for i in idx:
        anchor = "middle" if 0 < i < len(pts) - 1 else ("start" if i == 0 else "end")
        parts.append(
            '<text class="axis" x="%.1f" y="%d" text-anchor="%s">%s</text>'
            % (x_of(i), H - 12, anchor, esc(pts[i][0][5:]))
        )

    parts.append("</svg>")
    return "".join(parts)


def photo_html(ph, pet_id):
    cap = esc(ph["caption"] or "")
    return """
      <figure class="album-item">
        <img src="%s" alt="%s">
        <figcaption>%s
          <form method="post" action="/pets/%d/photos/%d/delete" onsubmit="return confirm('删除这张照片？')">
            <button class="link-danger" type="submit">删除</button>
          </form>
        </figcaption>
      </figure>""" % (esc(ph["url"]), cap, cap, pet_id, ph["id"])


# --------------------------------------------------------------------------
# 请求处理
# --------------------------------------------------------------------------
class App(BaseHTTPRequestHandler):
    server_version = "PetRecords/1.0"

    # ---------- 基础输出 ----------
    def send_html(self, body, code=200):
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, location, code=303):
        self.send_response(code)
        self.send_header("Location", location)
        self.end_headers()

    def serve_static(self, path):
        rel = urllib.parse.unquote(path[len("/static/"):])
        full = os.path.realpath(os.path.join(STATIC_DIR, rel))
        if not full.startswith(os.path.realpath(STATIC_DIR) + os.sep) or not os.path.isfile(full):
            self.send_error(404)
            return
        ctype = mimetypes.guess_type(full)[0] or "application/octet-stream"
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=3600")
        self.end_headers()
        self.wfile.write(data)

    def read_body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def form(self):
        raw = self.read_body().decode("utf-8", "replace")
        return {k: v[0].strip() for k, v in urllib.parse.parse_qs(raw, keep_blank_values=True).items()}

    def log_message(self, fmt, *args):
        sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---------- GET ----------
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(parsed.query).items()}
        try:
            if path.startswith("/static/"):
                return self.serve_static(path)
            if path == "/":
                return self.page_home()
            if path == "/pets":
                return self.page_pets(qs)
            if path == "/pets/new":
                return self.page_pet_form(None, qs.get("client_id"))
            if path == "/clients":
                return self.page_clients()
            if path == "/clients/new":
                return self.page_client_form()

            m = re.fullmatch(r"/pets/(\d+)", path)
            if m:
                return self.page_pet_detail(int(m.group(1)))
            m = re.fullmatch(r"/pets/(\d+)/edit", path)
            if m:
                return self.page_pet_form(int(m.group(1)), None)

            self.send_html(render("404.html", title="页面不存在"), 404)
        except Exception:
            traceback.print_exc()
            self.send_html(render("404.html", title="出错了") + "", 500)

    # ---------- POST ----------
    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path.rstrip("/") or "/"
        try:
            if path == "/api/upload":
                return self.api_upload()
            if path == "/clients/new":
                return self.save_client()
            if path == "/pets/new":
                return self.save_pet(None)
            if path == "/pets/new/client":
                return self.quick_client()
            m = re.fullmatch(r"/pets/(\d+)/edit", path)
            if m:
                return self.save_pet(int(m.group(1)))
            m = re.fullmatch(r"/pets/(\d+)/events", path)
            if m:
                return self.add_event(int(m.group(1)))
            m = re.fullmatch(r"/pets/(\d+)/weights", path)
            if m:
                return self.add_weight(int(m.group(1)))
            m = re.fullmatch(r"/pets/(\d+)/photos", path)
            if m:
                return self.add_photo(int(m.group(1)))
            m = re.fullmatch(r"/pets/(\d+)/events/(\d+)/delete", path)
            if m:
                return self.delete_row("health_events", int(m.group(2)), int(m.group(1)))
            m = re.fullmatch(r"/pets/(\d+)/weights/(\d+)/delete", path)
            if m:
                return self.delete_row("weights", int(m.group(2)), int(m.group(1)))
            m = re.fullmatch(r"/pets/(\d+)/photos/(\d+)/delete", path)
            if m:
                return self.delete_row("photos", int(m.group(2)), int(m.group(1)))
            self.send_error(404)
        except Exception:
            traceback.print_exc()
            self.send_html("<p>操作失败，请返回重试。</p>", 500)

    # ---------- 页面：首页提醒 ----------
    def page_home(self):
        conn = get_db()
        pet_count = conn.execute("SELECT COUNT(*) c FROM pets WHERE archived=0").fetchone()["c"]
        client_count = conn.execute("SELECT COUNT(*) c FROM clients").fetchone()["c"]
        rows = conn.execute(
            """
            SELECT e.*, p.name AS pet_name, p.species, p.breed, p.allergy,
                   c.name AS client_name, c.phone
            FROM health_events e
            JOIN pets p ON p.id = e.pet_id
            LEFT JOIN clients c ON c.id = p.client_id
            WHERE e.next_due IS NOT NULL AND e.next_due <> '' AND p.archived = 0
            ORDER BY e.next_due
            """
        ).fetchall()
        conn.close()

        buckets = {"overdue": [], "week": [], "month": []}
        for r in rows:
            n = days_until(r["next_due"])
            if n is None:
                continue
            if n < 0:
                buckets["overdue"].append((n, r))
            elif n <= 7:
                buckets["week"].append((n, r))
            elif n <= 30:
                buckets["month"].append((n, r))

        def rows_html(items):
            if not items:
                return '<tr><td colspan="5" class="empty">暂无</td></tr>'
            out = []
            for n, r in items:
                out.append(
                    """
                    <tr>
                      <td><a class="strong" href="/pets/%d">%s</a><div class="sub">%s</div></td>
                      <td>%s<div class="sub">%s</div></td>
                      <td>%s</td>
                      <td>%s</td>
                      <td>%s</td>
                    </tr>"""
                    % (
                        r["pet_id"],
                        esc(r["pet_name"]),
                        esc(" · ".join(x for x in [r["species"], r["breed"]] if x)),
                        esc(r["kind"]),
                        esc(r["item_name"] or ""),
                        esc(r["next_due"]),
                        status_tag(r["next_due"]),
                        esc(r["client_name"] or "-") + ("<div class='sub'>%s</div>" % esc(r["phone"]) if r["phone"] else ""),
                    )
                )
            return "".join(out)

        body = render(
            "index.html",
            title="到期提醒",
            pet_count=pet_count,
            client_count=client_count,
            overdue_count=len(buckets["overdue"]),
            week_count=len(buckets["week"]),
            month_count=len(buckets["month"]),
            overdue_rows=rows_html(buckets["overdue"]),
            week_rows=rows_html(buckets["week"]),
            month_rows=rows_html(buckets["month"]),
        )
        self.send_html(body)

    # ---------- 页面：宠物列表 ----------
    def page_pets(self, qs):
        q = (qs.get("q") or "").strip()
        client_id = qs.get("client_id") or ""
        sql = """
            SELECT p.*, c.name AS client_name, c.phone AS client_phone
            FROM pets p LEFT JOIN clients c ON c.id = p.client_id
            WHERE p.archived = 0
        """
        args = []
        if q:
            sql += " AND (p.name LIKE ? OR p.breed LIKE ? OR c.name LIKE ? OR c.phone LIKE ?)"
            like = "%" + q + "%"
            args += [like, like, like, like]
        if client_id.isdigit():
            sql += " AND p.client_id = ?"
            args.append(int(client_id))
        sql += " ORDER BY p.id DESC"
        conn = get_db()
        rows = conn.execute(sql, args).fetchall()
        conn.close()
        cards = "".join(pet_card_html(r) for r in rows) or '<p class="empty">没有找到符合条件的宠物。</p>'
        body = render(
            "pets.html",
            title="宠物档案",
            q=esc(q),
            client_id=esc(client_id),
            cards=cards,
            count=len(rows),
        )
        self.send_html(body)

    # ---------- 页面：客户列表 ----------
    def page_clients(self):
        conn = get_db()
        rows = conn.execute(
            """
            SELECT c.*, (SELECT COUNT(*) FROM pets p WHERE p.client_id = c.id AND p.archived = 0) AS pet_count
            FROM clients c ORDER BY c.id DESC
            """
        ).fetchall()
        conn.close()
        if rows:
            items = "".join(
                """
                <tr>
                  <td><span class="strong">%s</span></td>
                  <td>%s</td>
                  <td>%s</td>
                  <td>%s</td>
                  <td><a href="/pets?client_id=%d">%d 只</a></td>
                  <td class="sub">%s</td>
                </tr>"""
                % (
                    esc(r["name"]),
                    esc(r["phone"] or "-"),
                    esc(r["wechat"] or "-"),
                    esc(r["source"] or "-"),
                    r["id"],
                    r["pet_count"],
                    esc(r["note"] or ""),
                )
                for r in rows
            )
        else:
            items = '<tr><td colspan="6" class="empty">还没有客户，先添加一位。</td></tr>'
        body = render("clients.html", title="客户", rows=items, count=len(rows))
        self.send_html(body)

    def page_client_form(self):
        self.send_html(render("client_form.html", title="新增客户"))

    # ---------- 页面：宠物详情 ----------
    def page_pet_detail(self, pet_id):
        conn = get_db()
        pet = conn.execute("SELECT * FROM pets WHERE id = ?", (pet_id,)).fetchone()
        if not pet:
            conn.close()
            return self.send_html(render("404.html", title="找不到这只宠物"), 404)
        client = None
        if pet["client_id"]:
            client = conn.execute("SELECT * FROM clients WHERE id = ?", (pet["client_id"],)).fetchone()
        events = conn.execute(
            "SELECT * FROM health_events WHERE pet_id = ? ORDER BY event_date DESC, id DESC", (pet_id,)
        ).fetchall()
        weights = conn.execute(
            "SELECT * FROM weights WHERE pet_id = ? ORDER BY record_date ASC", (pet_id,)
        ).fetchall()
        photos = conn.execute(
            "SELECT * FROM photos WHERE pet_id = ? ORDER BY id DESC", (pet_id,)
        ).fetchall()
        conn.close()

        allergy_box = ""
        if pet["allergy"]:
            allergy_box = (
                '<div class="alert-danger"><strong>过敏史</strong><p>%s</p></div>' % esc(pet["allergy"])
            )
        care_box = ""
        if pet["care_note"]:
            care_box = '<div class="alert-warn"><strong>护理注意</strong><p>%s</p></div>' % esc(pet["care_note"])

        info = [
            ("品种", " · ".join(x for x in [pet["species"], pet["breed"]] if x)),
            ("性别", pet["sex"]),
            ("生日", (pet["birthday"] or "") + ("（%s）" % age_text(pet["birthday"]) if pet["birthday"] else "")),
            ("领养/到家", pet["adopted_at"]),
            ("来源", pet["origin"]),
            ("毛色", pet["color"]),
            ("绝育", pet["neutered"]),
            ("芯片号", pet["chip_no"]),
            ("免疫证号", pet["vaccine_cert"]),
        ]
        info_html = "".join(
            '<div class="kv"><span>%s</span><b>%s</b></div>' % (k, esc(v or "-")) for k, v in info
        )

        extra_html = ""
        for label, key in [("既往病史", "medical_history"), ("常用药", "meds"), ("备注", "note")]:
            if pet[key]:
                extra_html += '<div class="block"><h3>%s</h3><p>%s</p></div>' % (label, esc(pet[key]))

        client_html = '<p class="empty">未关联客户</p>'
        if client:
            client_html = """
              <div class="kv"><span>姓名</span><b><a href="/pets?client_id=%d">%s</a></b></div>
              <div class="kv"><span>电话</span><b>%s</b></div>
              <div class="kv"><span>微信</span><b>%s</b></div>
              <div class="kv"><span>地址</span><b>%s</b></div>""" % (
                client["id"],
                esc(client["name"]),
                esc(client["phone"] or "-"),
                esc(client["wechat"] or "-"),
                esc(client["address"] or "-"),
            )

        events_html = "".join(event_row_html(e) for e in events) or '<tr><td colspan="8" class="empty">还没有记录</td></tr>'
        weights_html = "".join(weight_row_html(w, pet_id) for w in weights) or '<tr><td colspan="5" class="empty">还没有记录</td></tr>'
        photos_html = "".join(photo_html(p, pet_id) for p in photos) or '<p class="empty">相册还是空的。</p>'

        latest = weights[-1] if weights else None
        latest_weight = "%.1f kg（%s）" % (latest["weight"], latest["record_date"]) if latest else "暂无"

        body = render(
            "pet_detail.html",
            title=esc(pet["name"]),
            pet_id=pet_id,
            pet_name=esc(pet["name"]),
            photo_block=thumb_html(pet),
            allergy_box=allergy_box,
            care_box=care_box,
            info_html=info_html,
            extra_html=extra_html,
            client_html=client_html,
            events_html=events_html,
            event_count=len(events),
            weights_html=weights_html,
            weight_chart=weight_svg(weights),
            latest_weight=latest_weight,
            photos_html=photos_html,
            today=today_str(),
        )
        self.send_html(body)

    # ---------- 页面：宠物表单 ----------
    def page_pet_form(self, pet_id, client_id):
        conn = get_db()
        pet = None
        if pet_id:
            pet = conn.execute("SELECT * FROM pets WHERE id = ?", (pet_id,)).fetchone()
            if not pet:
                conn.close()
                return self.send_html(render("404.html", title="找不到这只宠物"), 404)
        conn.close()

        if pet:
            action = "/pets/%d/edit" % pet_id
            heading = "编辑档案"
            selected_client = pet["client_id"]
            photo_val = pet["photo"] or ""
        else:
            action = "/pets/new"
            heading = "新增宠物"
            selected_client = client_id
            photo_val = ""

        photo_preview = (
            '<img id="photoPreview" class="cover-preview" src="%s" alt="">' % esc(photo_val)
            if photo_val
            else '<img id="photoPreview" class="cover-preview" src="" alt="" style="display:none">'
        )

        sex = pet["sex"] if pet else ""
        species = pet["species"] if pet else "狗"
        neutered = pet["neutered"] if pet else ""

        def sel(options, current):
            return "".join(
                '<option value="%s"%s>%s</option>' % (o, " selected" if o == (current or "") else "", o)
                for o in options
            )

        text_fields = [
            "name", "breed", "birthday", "adopted_at", "origin", "color", "chip_no",
            "vaccine_cert", "allergy", "medical_history", "meds", "care_note", "note",
        ]
        vals = {}
        for key in text_fields:
            raw = pet[key] if pet else None
            vals[key] = esc(raw) if raw else ""

        body = render(
            "pet_form.html",
            title=heading,
            heading=heading,
            action=action,
            photo_preview=photo_preview,
            photo_val=esc(photo_val),
            client_options=client_options(selected_client),
            species_options=sel(["狗", "猫", "兔", "鸟", "爬宠", "其他"], species),
            sex_options=sel(["公", "母", "未知"], sex),
            neutered_options=sel(["", "已绝育", "未绝育", "计划中"], neutered),
            **vals
        )
        self.send_html(body)

    # ---------- 保存：客户 ----------
    def save_client(self):
        f = self.form()
        if not f.get("name"):
            return self.redirect("/clients/new")
        conn = get_db()
        conn.execute(
            "INSERT INTO clients (name, phone, wechat, address, source, note, created_at) VALUES (?,?,?,?,?,?,?)",
            (f.get("name"), f.get("phone"), f.get("wechat"), f.get("address"), f.get("source"), f.get("note"), datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
        conn.close()
        self.redirect("/clients")

    def quick_client(self):
        """从宠物表单里一键建客户，然后跳回新增宠物并选中。"""
        f = self.form()
        name = f.get("name") or ""
        if not name:
            return self.redirect("/pets/new")
        conn = get_db()
        cur = conn.execute(
            "INSERT INTO clients (name, phone, created_at) VALUES (?,?,?)",
            (name, f.get("phone"), datetime.now().isoformat(timespec="seconds")),
        )
        cid = cur.lastrowid
        conn.commit()
        conn.close()
        self.redirect("/pets/new?client_id=%d" % cid)

    # ---------- 保存：宠物 ----------
    def save_pet(self, pet_id):
        f = self.form()
        if not f.get("name"):
            return self.redirect("/pets/new")
        fields = [
            "client_id", "name", "species", "breed", "sex", "birthday", "adopted_at", "origin",
            "color", "neutered", "chip_no", "vaccine_cert", "photo", "allergy",
            "medical_history", "meds", "care_note", "note",
        ]
        values = []
        for key in fields:
            val = f.get(key)
            if key == "client_id":
                val = int(val) if val and val.isdigit() else None
            elif val == "":
                val = None
            values.append(val)

        conn = get_db()
        if pet_id:
            sets = ", ".join("%s = ?" % k for k in fields)
            conn.execute("UPDATE pets SET %s WHERE id = ?" % sets, values + [pet_id])
            target = pet_id
        else:
            cols = ", ".join(fields + ["created_at"])
            marks = ", ".join("?" * (len(fields) + 1))
            cur = conn.execute(
                "INSERT INTO pets (%s) VALUES (%s)" % (cols, marks),
                values + [datetime.now().isoformat(timespec="seconds")],
            )
            target = cur.lastrowid
        conn.commit()
        conn.close()
        self.redirect("/pets/%d" % target)

    # ---------- 健康事件 ----------
    def add_event(self, pet_id):
        f = self.form()
        if not f.get("event_date"):
            return self.redirect("/pets/%d" % pet_id)
        conn = get_db()
        conn.execute(
            """INSERT INTO health_events
               (pet_id, kind, event_date, next_due, item_name, clinic, batch_no, result, cost, note, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (
                pet_id,
                f.get("kind") or "疫苗",
                f["event_date"],
                f.get("next_due") or None,
                f.get("item_name"),
                f.get("clinic"),
                f.get("batch_no"),
                f.get("result"),
                float(f["cost"]) if f.get("cost") else None,
                f.get("note"),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
        conn.close()
        self.redirect("/pets/%d#health" % pet_id)

    # ---------- 体重 ----------
    def add_weight(self, pet_id):
        f = self.form()
        if not f.get("weight"):
            return self.redirect("/pets/%d" % pet_id)
        try:
            w = float(f["weight"])
        except ValueError:
            return self.redirect("/pets/%d" % pet_id)
        conn = get_db()
        conn.execute(
            "INSERT INTO weights (pet_id, record_date, weight, source, recorder, created_at) VALUES (?,?,?,?,?,?)",
            (
                pet_id,
                f.get("record_date") or today_str(),
                w,
                f.get("source") or "手动",
                f.get("recorder"),
                datetime.now().isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
        conn.close()
        self.redirect("/pets/%d#weight" % pet_id)

    # ---------- 相册 ----------
    def add_photo(self, pet_id):
        f = self.form()
        if not f.get("url"):
            return self.redirect("/pets/%d" % pet_id)
        conn = get_db()
        conn.execute(
            "INSERT INTO photos (pet_id, url, caption, created_at) VALUES (?,?,?,?)",
            (pet_id, f["url"], f.get("caption"), datetime.now().isoformat(timespec="seconds")),
        )
        conn.commit()
        conn.close()
        self.redirect("/pets/%d#album" % pet_id)

    def delete_row(self, table, row_id, pet_id):
        conn = get_db()
        conn.execute("DELETE FROM %s WHERE id = ? AND pet_id = ?" % table, (row_id, pet_id))
        conn.commit()
        conn.close()
        self.redirect("/pets/%d" % pet_id)

    # ---------- 图片上传（前端转 base64 后 POST JSON） ----------
    def api_upload(self):
        try:
            payload = json.loads(self.read_body().decode("utf-8"))
            raw = payload.get("data") or ""
            match = re.match(r"data:image/(png|jpeg|jpg|webp|gif);base64,(.+)", raw, re.S)
            if not match:
                return self.send_json({"ok": False, "error": "只支持图片文件"}, 400)
            ext = "jpg" if match.group(1) in ("jpeg", "jpg") else match.group(1)
            blob = base64.b64decode(match.group(2))
            if len(blob) > 8 * 1024 * 1024:
                return self.send_json({"ok": False, "error": "图片太大了（上限 8MB）"}, 400)
            filename = "%s.%s" % (uuid.uuid4().hex, ext)
            with open(os.path.join(UPLOAD_DIR, filename), "wb") as f:
                f.write(blob)
            return self.send_json({"ok": True, "url": "/static/uploads/" + filename})
        except Exception:
            traceback.print_exc()
            return self.send_json({"ok": False, "error": "上传失败"}, 500)


def main():
    init_db()
    host = sys.argv[1] if len(sys.argv) > 1 else "127.0.0.1"
    port = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
    server = ThreadingHTTPServer((host, port), App)
    print("宠物档案已启动： http://%s:%d" % (host, port))
    print("数据库： %s" % DB_PATH)
    print("按 Ctrl+C 停止")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止")


if __name__ == "__main__":
    main()
