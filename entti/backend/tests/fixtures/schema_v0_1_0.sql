-- v0.1.0 数据库结构，由 entti-api:0.1.0 镜像实际建库后从 sqlite_master 导出。
-- 用于测试旧库迁移：迁移代码必须能处理 NAS 上真实存在的这份结构。
-- FTS5 的影子表（cases_fts_data 等）由 CREATE VIRTUAL TABLE 自动生成，这里不列。

CREATE TABLE cases (
	id INTEGER NOT NULL, 
	subject_code VARCHAR(20) NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	name_pinyin VARCHAR(128) NOT NULL, 
	pinyin_locked BOOLEAN NOT NULL, 
	hospital_id VARCHAR(32) NOT NULL, 
	surgery_date DATE NOT NULL, 
	surgery_name VARCHAR(128), 
	surgery_abbr VARCHAR(32), 
	room VARCHAR(32), 
	anesthesiologist VARCHAR(64), 
	tool VARCHAR(32), 
	attempts INTEGER, 
	subjective_grade INTEGER, 
	ids_score INTEGER, 
	suggested_grade VARCHAR(4), 
	special_notes JSON, 
	status VARCHAR(16) NOT NULL, 
	form_version VARCHAR(16), 
	form_json JSON, 
	scores_json JSON, 
	severity_json JSON, 
	created_by VARCHAR(64), 
	updated_by VARCHAR(64), 
	reviewed_by VARCHAR(64), 
	review_comment TEXT, 
	reviewed_at DATETIME, 
	created_at DATETIME NOT NULL, 
	updated_at DATETIME NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_cases_status ON cases (status);

CREATE INDEX ix_cases_surgery_date ON cases (surgery_date);

CREATE INDEX ix_cases_room ON cases (room);

CREATE INDEX ix_cases_name_pinyin ON cases (name_pinyin);

CREATE UNIQUE INDEX ix_cases_subject_code ON cases (subject_code);

CREATE INDEX ix_cases_hospital_id ON cases (hospital_id);

CREATE INDEX ix_cases_name ON cases (name);

CREATE INDEX ix_cases_subjective_grade ON cases (subjective_grade);

CREATE INDEX ix_cases_anesthesiologist ON cases (anesthesiologist);

CREATE INDEX ix_cases_suggested_grade ON cases (suggested_grade);

CREATE INDEX ix_cases_tool ON cases (tool);

CREATE TABLE dictionaries (
	id INTEGER NOT NULL, 
	type VARCHAR(32) NOT NULL, 
	"key" VARCHAR(64) NOT NULL, 
	value VARCHAR(128) NOT NULL, 
	sort INTEGER NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_dict_type_key UNIQUE (type, "key")
);

CREATE INDEX ix_dictionaries_type ON dictionaries (type);

CREATE TABLE audit_logs (
	id INTEGER NOT NULL, 
	operator VARCHAR(64), 
	client_ip VARCHAR(64), 
	action VARCHAR(48) NOT NULL, 
	target_type VARCHAR(32), 
	target_id VARCHAR(64), 
	detail JSON, 
	ts DATETIME NOT NULL, 
	PRIMARY KEY (id)
);

CREATE INDEX ix_audit_logs_action ON audit_logs (action);

CREATE INDEX ix_audit_logs_ts ON audit_logs (ts);

CREATE INDEX ix_audit_logs_operator ON audit_logs (operator);

CREATE TABLE users (
	id INTEGER NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(128), 
	display_name VARCHAR(64), 
	role VARCHAR(16) NOT NULL, 
	active BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (username)
);

CREATE TABLE videos (
	id INTEGER NOT NULL, 
	case_id INTEGER NOT NULL, 
	seq INTEGER, 
	file_path VARCHAR(512) NOT NULL, 
	final_name VARCHAR(256) NOT NULL, 
	original_name VARCHAR(256) NOT NULL, 
	size INTEGER, 
	sha256 VARCHAR(64) NOT NULL, 
	duration FLOAT, 
	width INTEGER, 
	height INTEGER, 
	fps FLOAT, 
	codec VARCHAR(32), 
	qc_flags JSON, 
	playable BOOLEAN NOT NULL, 
	thumbnail_path VARCHAR(512), 
	preview_path VARCHAR(512), 
	recorded_at DATETIME, 
	ingested_by VARCHAR(64), 
	ingested_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(case_id) REFERENCES cases (id) ON DELETE CASCADE
);

CREATE INDEX ix_videos_case_id ON videos (case_id);

CREATE UNIQUE INDEX ix_videos_sha256 ON videos (sha256);

CREATE INDEX ix_videos_final_name ON videos (final_name);

CREATE TABLE schedule (
	id INTEGER NOT NULL, 
	date DATE NOT NULL, 
	room VARCHAR(32), 
	name VARCHAR(64) NOT NULL, 
	hospital_id VARCHAR(32) NOT NULL, 
	surgery_name VARCHAR(128), 
	anesthesiologist VARCHAR(64), 
	case_id INTEGER, 
	created_by VARCHAR(64), 
	created_at DATETIME NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_schedule_day_patient_room UNIQUE (date, hospital_id, room), 
	FOREIGN KEY(case_id) REFERENCES cases (id)
);

CREATE INDEX ix_schedule_date ON schedule (date);

CREATE INDEX ix_schedule_case_id ON schedule (case_id);

CREATE INDEX ix_schedule_name ON schedule (name);

CREATE INDEX ix_schedule_hospital_id ON schedule (hospital_id);

CREATE VIRTUAL TABLE cases_fts USING fts5(
           name, name_pinyin, hospital_id, surgery_name, diagnosis, special_notes,
           content='', tokenize="unicode61"
       );

CREATE TRIGGER cases_fts_ai AFTER INSERT ON cases BEGIN
           INSERT INTO cases_fts(rowid, name, name_pinyin, hospital_id, surgery_name,
                                 diagnosis, special_notes)
           VALUES (new.id, new.name, new.name_pinyin, new.hospital_id,
                   COALESCE(new.surgery_name,''),
                   COALESCE(json_extract(new.form_json,'$.diagnosis'),''),
                   COALESCE(new.special_notes,''));
       END;

CREATE TRIGGER cases_fts_ad AFTER DELETE ON cases BEGIN
           INSERT INTO cases_fts(cases_fts, rowid, name, name_pinyin, hospital_id,
                                 surgery_name, diagnosis, special_notes)
           VALUES ('delete', old.id, old.name, old.name_pinyin, old.hospital_id,
                   COALESCE(old.surgery_name,''),
                   COALESCE(json_extract(old.form_json,'$.diagnosis'),''),
                   COALESCE(old.special_notes,''));
       END;

CREATE TRIGGER cases_fts_au AFTER UPDATE ON cases BEGIN
           INSERT INTO cases_fts(cases_fts, rowid, name, name_pinyin, hospital_id,
                                 surgery_name, diagnosis, special_notes)
           VALUES ('delete', old.id, old.name, old.name_pinyin, old.hospital_id,
                   COALESCE(old.surgery_name,''),
                   COALESCE(json_extract(old.form_json,'$.diagnosis'),''),
                   COALESCE(old.special_notes,''));
           INSERT INTO cases_fts(rowid, name, name_pinyin, hospital_id, surgery_name,
                                 diagnosis, special_notes)
           VALUES (new.id, new.name, new.name_pinyin, new.hospital_id,
                   COALESCE(new.surgery_name,''),
                   COALESCE(json_extract(new.form_json,'$.diagnosis'),''),
                   COALESCE(new.special_notes,''));
       END;
