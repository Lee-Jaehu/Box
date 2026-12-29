-- 실계좌 주문 승인. docs/15. 이미 만든 DB에는 `stockdash init-db`를 다시 실행하면 더해진다.
-- 승인 표(approval)는 schema.sql에 있다. 여기서는 연습 표시와, 주문 직전에 다시 확인한 결과를 더한다.

-- 실계좌로 주문을 보내는 프로그램이 없는 동안의 승인은 모두 연습이다. 화면의 DB 계정은 이 칸을 바꿀 수 없다(deploy/web_role.sql)
ALTER TABLE approval ADD COLUMN practice boolean NOT NULL DEFAULT true;
ALTER TABLE approval ADD COLUMN seen jsonb NOT NULL DEFAULT '{}';                                  -- 승인할 때 화면에 보인 값
ALTER TABLE approval ADD CHECK (expires_at > granted_at), ADD CHECK (price_bound IS NULL OR price_bound > 0);

CREATE TABLE approval_check (            -- 개장 10분 뒤, 주문 직전의 재확인. 승인마다 한 번만 적는다
  approval_id bigint PRIMARY KEY REFERENCES approval, at timestamptz NOT NULL,
  reason text,                           -- 비어 있으면 통과
  price int, qty int, binding text, limits jsonb NOT NULL DEFAULT '{}',                            -- 통과했을 때 주문했을 가격과 수량, 수량을 정한 한도
  CHECK (reason IS NOT NULL OR (price > 0 AND qty > 0 AND binding IS NOT NULL))
);

-- 승인은 거둘 수만 있다. 내용을 고치거나 거둔 것을 되살리거나, 이미 확인한 것을 거둘 수 없다
CREATE FUNCTION approval_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF to_jsonb(NEW) - 'revoked_at' IS DISTINCT FROM to_jsonb(OLD) - 'revoked_at' OR OLD.revoked_at IS NOT NULL OR NEW.revoked_at IS NULL THEN
    RAISE EXCEPTION '승인은 취소만 할 수 있습니다';
  END IF;
  IF EXISTS (SELECT 1 FROM approval_check WHERE approval_id = OLD.id) OR EXISTS (SELECT 1 FROM order_intent WHERE approval_id = OLD.id) THEN
    RAISE EXCEPTION '주문 단계로 넘어간 승인은 취소할 수 없습니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER approval_only_revoke BEFORE UPDATE ON approval FOR EACH ROW EXECUTE FUNCTION approval_guard();
CREATE TRIGGER no_delete BEFORE DELETE ON approval FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON approval FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_change BEFORE UPDATE OR DELETE ON approval_check FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_truncate BEFORE TRUNCATE ON approval_check FOR EACH STATEMENT EXECUTE FUNCTION forbid_change();

-- 나중에 주문 프로그램을 만들어도 연습으로 받은 승인으로는 주문할 수 없다
CREATE FUNCTION no_order_from_practice() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM approval WHERE id = NEW.approval_id AND NOT practice AND revoked_at IS NULL) THEN
    RAISE EXCEPTION '연습이거나 취소한 승인으로는 주문할 수 없습니다';
  END IF;
  RETURN NEW;
END $$;
CREATE TRIGGER approved_for_real BEFORE INSERT ON order_intent FOR EACH ROW EXECUTE FUNCTION no_order_from_practice();

ALTER TABLE push_kind DROP CONSTRAINT push_kind_kind_check;
ALTER TABLE push_kind ADD CONSTRAINT push_kind_kind_check CHECK (kind IN ('brief','filing','move','spot','surge','check','halt','login','test','approve','approved'));
