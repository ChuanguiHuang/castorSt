"""Initial news and collection schema. Raw observations are retained indefinitely."""

from alembic import op


revision = "0001_news"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
        CREATE TABLE news.channels (
            channel_code text PRIMARY KEY,
            channel_name text NOT NULL,
            request_category text NOT NULL UNIQUE,
            description text,
            display_order smallint NOT NULL UNIQUE,
            is_active boolean NOT NULL DEFAULT true
        )
    """)
    op.execute("""
        INSERT INTO news.channels (channel_code, channel_name, request_category, display_order)
        VALUES ('all', '全部', '', 1),
               ('red', '加红', 'red', 2),
               ('announcement', '公司', 'announcement', 3),
               ('watch', '看盘', 'watch', 4),
               ('hk_us', '港美股', 'hk_us', 5),
               ('fund', '基金', 'fund', 6),
               ('remind', '提醒', 'remind', 7)
    """)
    op.execute("""
        CREATE TABLE system.crawl_tasks (
            task_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            batch_id uuid NOT NULL,
            channel_code text NOT NULL REFERENCES news.channels,
            fetch_mode text NOT NULL CHECK (fetch_mode IN
                ('historical','realtime','backfill','recheck','import')),
            range_start timestamptz NOT NULL,
            range_end timestamptz,
            status text NOT NULL DEFAULT 'pending' CHECK (status IN
                ('pending','running','success','partial','failed','cancelled')),
            page_count integer NOT NULL DEFAULT 0 CHECK (page_count >= 0),
            raw_count bigint NOT NULL DEFAULT 0 CHECK (raw_count >= 0),
            unique_count bigint NOT NULL DEFAULT 0 CHECK (unique_count >= 0),
            duplicate_count bigint NOT NULL DEFAULT 0 CHECK (duplicate_count >= 0),
            rejected_count bigint NOT NULL DEFAULT 0 CHECK (rejected_count >= 0),
            retry_count integer NOT NULL DEFAULT 0 CHECK (retry_count >= 0),
            started_at timestamptz,
            finished_at timestamptz,
            error_message text,
            UNIQUE (task_id, channel_code),
            CHECK (CASE WHEN range_end IS NULL THEN fetch_mode = 'realtime'
                        ELSE range_end > range_start END),
            CHECK (finished_at >= started_at)
        )
    """)
    op.execute("""
        CREATE TABLE system.checkpoints (
            checkpoint_key text PRIMARY KEY,
            channel_code text NOT NULL REFERENCES news.channels,
            fetch_mode text NOT NULL CHECK (fetch_mode IN
                ('historical','realtime','backfill','recheck','import')),
            task_id uuid,
            cursor_time bigint NOT NULL CHECK (cursor_time >= 0),
            cursor_ids text[] NOT NULL DEFAULT '{}',
            range_start timestamptz,
            range_end timestamptz,
            last_success_at timestamptz,
            updated_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (task_id, channel_code) REFERENCES system.crawl_tasks (task_id, channel_code),
            CHECK (range_end > range_start)
        )
    """)
    op.execute("""
        CREATE TABLE system.archive_tasks (
            archive_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            publish_date date NOT NULL,
            archive_version integer NOT NULL CHECK (archive_version > 0),
            schema_version text NOT NULL,
            snapshot_at timestamptz NOT NULL,
            file_path text,
            file_size bigint CHECK (file_size >= 0),
            file_hash text CHECK (file_hash ~ '^[0-9a-f]{64}$'),
            article_count bigint CHECK (article_count >= 0),
            observation_count bigint CHECK (observation_count >= 0),
            channel_counts jsonb,
            validation_result jsonb,
            status text NOT NULL DEFAULT 'pending' CHECK (status IN
                ('pending','running','success','partial','failed','cancelled')),
            created_at timestamptz NOT NULL DEFAULT now(),
            finished_at timestamptz,
            error_message text,
            UNIQUE (publish_date, archive_version)
        )
    """)
    op.execute("""
        CREATE TABLE system.rejected_items (
            rejected_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            task_id uuid NOT NULL,
            channel_code text NOT NULL REFERENCES news.channels,
            fetched_at timestamptz NOT NULL,
            request_last_time bigint,
            raw_payload text NOT NULL,
            error_type text NOT NULL,
            error_message text,
            resolved boolean NOT NULL DEFAULT false,
            resolved_at timestamptz,
            FOREIGN KEY (task_id, channel_code) REFERENCES system.crawl_tasks (task_id, channel_code),
            CHECK (resolved = (resolved_at IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE TABLE news.articles (
            news_key text PRIMARY KEY,
            source text NOT NULL CHECK (source <> ''),
            source_id text NOT NULL CHECK (source_id <> ''),
            ctime bigint NOT NULL CHECK (ctime > 0),
            modified_time bigint,
            published_at timestamptz GENERATED ALWAYS AS (to_timestamp(ctime)) STORED,
            modified_at timestamptz GENERATED ALWAYS AS
                (CASE WHEN modified_time > 0 THEN to_timestamp(modified_time) END) STORED,
            first_seen_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            title text,
            brief text,
            content text,
            author text,
            user_id text,
            share_url text,
            level text,
            news_type integer,
            category text,
            bold integer,
            recommend integer,
            jpush integer,
            confirmed integer,
            is_top integer,
            in_roll integer,
            is_ad integer,
            is_fad integer,
            has_img integer,
            status integer,
            deny_comment integer,
            gray_share integer,
            reading_num bigint,
            comment_num bigint,
            share_num bigint,
            explain_num bigint,
            sort_score double precision,
            selected_observation_id uuid NOT NULL,
            has_label_variants boolean NOT NULL DEFAULT false,
            has_text_variants boolean NOT NULL DEFAULT false,
            created_at timestamptz NOT NULL DEFAULT now(),
            updated_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (source, source_id),
            CHECK (news_key = source || ':' || source_id),
            CHECK (last_seen_at >= first_seen_at)
        )
    """)
    op.execute("""
        CREATE TABLE news.versions (
            news_key text NOT NULL REFERENCES news.articles,
            payload_hash text NOT NULL CHECK (payload_hash ~ '^[0-9a-f]{64}$'),
            text_hash text NOT NULL CHECK (text_hash ~ '^[0-9a-f]{64}$'),
            label_hash text NOT NULL CHECK (label_hash ~ '^[0-9a-f]{64}$'),
            raw_json json NOT NULL CHECK (json_typeof(raw_json) = 'object'),
            source_modified_time bigint,
            created_at timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (news_key, payload_hash)
        )
    """)
    op.execute("""
        CREATE TABLE news.observations (
            observation_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
            news_key text NOT NULL REFERENCES news.articles,
            channel_code text NOT NULL REFERENCES news.channels,
            payload_hash text NOT NULL,
            task_id uuid,
            fetched_at timestamptz NOT NULL,
            request_last_time bigint,
            fetch_mode text NOT NULL CHECK (fetch_mode IN
                ('historical','realtime','backfill','recheck','import')),
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (news_key, observation_id),
            FOREIGN KEY (news_key, payload_hash) REFERENCES news.versions,
            FOREIGN KEY (task_id, channel_code) REFERENCES system.crawl_tasks (task_id, channel_code)
        )
    """)
    # The caller assigns an observation UUID before inserting the first article.
    op.execute("""
        ALTER TABLE news.articles ADD CONSTRAINT selected_observation_fk
        FOREIGN KEY (news_key, selected_observation_id)
        REFERENCES news.observations (news_key, observation_id)
        DEFERRABLE INITIALLY DEFERRED
    """)
    op.execute("""
        CREATE TABLE news.article_channels (
            news_key text NOT NULL REFERENCES news.articles,
            channel_code text NOT NULL REFERENCES news.channels,
            first_seen_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            PRIMARY KEY (news_key, channel_code),
            CHECK (last_seen_at >= first_seen_at)
        )
    """)
    op.execute("""
        CREATE TABLE news.subjects (
            subject_id bigint PRIMARY KEY,
            subject_name text NOT NULL,
            subject_description text,
            subject_img text,
            category_id bigint,
            plate_id bigint,
            channel text,
            attention_num bigint,
            is_attention boolean,
            is_reporter_subject boolean,
            raw_data jsonb NOT NULL,
            first_seen_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            CHECK (last_seen_at >= first_seen_at)
        )
    """)
    op.execute("""
        CREATE TABLE news.article_subjects (
            news_key text NOT NULL REFERENCES news.articles,
            subject_id bigint NOT NULL REFERENCES news.subjects,
            first_seen_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            PRIMARY KEY (news_key, subject_id),
            CHECK (last_seen_at >= first_seen_at)
        )
    """)
    op.execute("""
        CREATE TABLE news.article_securities (
            news_key text NOT NULL REFERENCES news.articles,
            source_field text NOT NULL,
            source_security_id text NOT NULL,
            security_name text,
            security_id bigint,
            exchange text,
            security_type text,
            relation_source text NOT NULL DEFAULT 'original'
                CHECK (relation_source IN ('original','rule','model','manual')),
            raw_data jsonb NOT NULL,
            first_seen_at timestamptz NOT NULL,
            last_seen_at timestamptz NOT NULL,
            PRIMARY KEY (news_key, source_field, source_security_id, relation_source),
            CHECK (last_seen_at >= first_seen_at)
        )
    """)
    op.execute("CREATE INDEX articles_time_idx ON news.articles (published_at DESC, news_key DESC)")
    op.execute("CREATE INDEX articles_level_idx ON news.articles (level, published_at DESC, news_key DESC)")
    op.execute("CREATE INDEX articles_update_idx ON news.articles (updated_at, news_key)")
    op.execute("CREATE INDEX observations_news_idx ON news.observations (news_key, fetched_at DESC)")
    op.execute("CREATE INDEX observations_channel_idx ON news.observations (channel_code, fetched_at DESC)")
    op.execute("CREATE INDEX article_channels_idx ON news.article_channels (channel_code, news_key)")
    op.execute("CREATE INDEX article_subjects_idx ON news.article_subjects (subject_id, news_key)")
    op.execute("CREATE INDEX article_security_code_idx ON news.article_securities (source_security_id, news_key)")
    op.execute("CREATE INDEX article_security_id_idx ON news.article_securities (security_id, news_key)")
    op.execute("CREATE INDEX crawl_tasks_range_idx ON system.crawl_tasks (channel_code, range_start, status)")
    op.execute("""
        CREATE FUNCTION system.touch_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            NEW.updated_at := clock_timestamp();
            RETURN NEW;
        END;
        $$
    """)
    for table in ("news.articles", "system.checkpoints"):
        op.execute(f"CREATE TRIGGER stamp_update BEFORE UPDATE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION system.touch_updated_at()")
    op.execute("REVOKE UPDATE ON news.versions, news.observations FROM castor_app")
    op.execute("REVOKE INSERT, UPDATE ON news.channels FROM castor_app")


def downgrade():
    raise RuntimeError("Refusing to discard retained news. Restore a verified backup to a separate instance.")
