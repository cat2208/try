-- 宠物档案系统表结构
PRAGMA foreign_keys = ON;

-- 客户
CREATE TABLE IF NOT EXISTS clients (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL,
    phone       TEXT,
    wechat      TEXT,
    address     TEXT,
    source      TEXT DEFAULT '到店',
    note        TEXT,
    created_at  TEXT NOT NULL
);

-- 宠物档案
CREATE TABLE IF NOT EXISTS pets (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    client_id     INTEGER REFERENCES clients(id) ON DELETE SET NULL,
    name          TEXT NOT NULL,
    species       TEXT DEFAULT '狗',
    breed         TEXT,
    sex           TEXT,
    birthday      TEXT,            -- 生日（可以是估算）
    adopted_at    TEXT,            -- 领养/到家日期
    origin        TEXT,
    color         TEXT,
    neutered      TEXT,
    chip_no       TEXT,
    vaccine_cert  TEXT,
    photo         TEXT,            -- 封面照片路径
    allergy       TEXT,            -- 过敏史，页面顶部红色警示
    medical_history TEXT,          -- 既往病史
    meds          TEXT,            -- 常用药
    care_note     TEXT,            -- 护理注意：怕吹风、会咬人、不能合笼等
    note          TEXT,
    archived      INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL
);

-- 健康事件流水：疫苗 / 驱虫 / 体检 / 就诊 / 手术
CREATE TABLE IF NOT EXISTS health_events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    pet_id      INTEGER NOT NULL REFERENCES pets(id) ON DELETE CASCADE,
    kind        TEXT NOT NULL,
    event_date  TEXT NOT NULL,
    next_due    TEXT,              -- 下次到期日，用于提醒
    item_name   TEXT,              -- 疫苗名 / 药品 / 检查项目
    clinic      TEXT,
    batch_no    TEXT,
    result      TEXT,
    cost        REAL,
    note        TEXT,
    created_at  TEXT NOT NULL
);

-- 体重记录：曲线数据来源
CREATE TABLE IF NOT EXISTS weights (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    pet_id      INTEGER NOT NULL REFERENCES pets(id) ON DELETE CASCADE,
    record_date TEXT NOT NULL,
    weight      REAL NOT NULL,
    source      TEXT DEFAULT '手动',
    recorder    TEXT,
    created_at  TEXT NOT NULL
);

-- 相册
CREATE TABLE IF NOT EXISTS photos (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    pet_id      INTEGER NOT NULL REFERENCES pets(id) ON DELETE CASCADE,
    url         TEXT NOT NULL,
    caption     TEXT,
    created_at  TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_pets_client   ON pets(client_id);
CREATE INDEX IF NOT EXISTS idx_events_pet    ON health_events(pet_id, event_date);
CREATE INDEX IF NOT EXISTS idx_events_due    ON health_events(next_due);
CREATE INDEX IF NOT EXISTS idx_weights_pet   ON weights(pet_id, record_date);
CREATE INDEX IF NOT EXISTS idx_photos_pet    ON photos(pet_id);
