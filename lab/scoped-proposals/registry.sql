-- Additive sandbox policies. Existing Registry personas keep their existing grants.
CREATE TABLE IF NOT EXISTS nsipa_security.proposal_grant (
    subject text PRIMARY KEY,
    household_id text NOT NULL,
    register_id text NOT NULL,
    first_subject text NOT NULL,
    second_subject text NOT NULL,
    expires_at timestamptz NOT NULL,
    CHECK (subject <> first_subject AND subject <> second_subject AND first_subject <> second_subject)
);
CREATE TABLE IF NOT EXISTS nsipa_security.proposal_origin (
    proposal_id text PRIMARY KEY,
    subject text NOT NULL REFERENCES nsipa_security.proposal_grant(subject),
    household_id text NOT NULL
);
REVOKE ALL ON nsipa_security.proposal_grant, nsipa_security.proposal_origin FROM PUBLIC, nsipa_registry_scoped;
CREATE OR REPLACE FUNCTION public.nsipa_proposal_target(h text, r text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT public.nsipa_scope()='proposer' AND EXISTS (
     SELECT 1 FROM nsipa_security.proposal_grant g
     WHERE g.subject=current_setting('nsipa.sub',true) AND g.household_id=h
       AND g.register_id=r AND g.expires_at>now())
$$;
CREATE OR REPLACE FUNCTION public.nsipa_proposal_visible(p text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS (SELECT 1 FROM nsipa_security.proposal_origin o
 JOIN nsipa_security.proposal_grant g ON g.subject=o.subject AND g.household_id=o.household_id
 LEFT JOIN public.g2p_register_change_requests c ON c.change_request_id=o.proposal_id
 WHERE o.proposal_id=p AND CASE public.nsipa_scope()
 WHEN 'proposer' THEN g.subject=current_setting('nsipa.sub',true) AND g.expires_at>now()
 WHEN 'level1' THEN g.first_subject=current_setting('nsipa.sub',true) AND c.awe_request_id IS NOT NULL AND c.awe_request_status_summary IN ('pending-stage1','in_review-stage1')
 WHEN 'level2' THEN g.second_subject=current_setting('nsipa.sub',true) AND c.awe_request_id IS NOT NULL AND c.awe_request_status_summary IN ('pending-stage2','in_review-stage2')
 ELSE false END)
$$;
CREATE OR REPLACE FUNCTION public.nsipa_proposal_origin_insert() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
BEGIN
 IF public.nsipa_scope()='proposer' THEN
  IF NOT public.nsipa_proposal_target(NEW.internal_record_id, NEW.register_id)
     OR NEW.section_register_id IS DISTINCT FROM NEW.register_id
     OR NEW.section_id IS DISTINCT FROM 'hh_dwelling_services'
     OR NEW.tab_id IS DISTINCT FROM 'household_housing_services_tab'
     OR NEW.approval_status IS DISTINCT FROM 'PENDING'
     OR NEW.awe_request_id IS NOT NULL OR NEW.approved_at IS NOT NULL THEN
   RAISE EXCEPTION 'Proposal outside the assigned household section';
  END IF;
  INSERT INTO nsipa_security.proposal_origin VALUES
    (NEW.change_request_id,current_setting('nsipa.sub',true),NEW.internal_record_id);
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS nsipa_proposal_origin_insert ON public.g2p_register_change_requests;
CREATE TRIGGER nsipa_proposal_origin_insert BEFORE INSERT ON public.g2p_register_change_requests
FOR EACH ROW EXECUTE FUNCTION public.nsipa_proposal_origin_insert();
CREATE OR REPLACE FUNCTION public.nsipa_proposal_payload_ok(p text, body jsonb) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT CASE WHEN public.nsipa_scope()<>'proposer' OR jsonb_typeof(body)<>'array' THEN false
 WHEN jsonb_array_length(body)<>1 THEN false ELSE EXISTS (
 SELECT 1 FROM nsipa_security.proposal_origin o JOIN nsipa_security.proposal_grant g USING(subject,household_id)
 WHERE o.proposal_id=p AND g.subject=current_setting('nsipa.sub',true) AND g.expires_at>now()
 AND body->0 = jsonb_build_object('internal_record_id',g.household_id,
 'edit_action','UPDATE','rooms_count',body->0->'rooms_count')
 AND jsonb_typeof(body->0->'rooms_count')='number' AND (body->0->>'rooms_count') ~ '^[1-9][0-9]?$') END
$$;
DROP POLICY IF EXISTS nsipa_proposal_household ON public.g2p_register_households;
CREATE POLICY nsipa_proposal_household ON public.g2p_register_households FOR SELECT TO nsipa_registry_scoped USING (
 public.nsipa_proposal_target(internal_record_id,'a0000000-0000-4000-8000-000000000002') OR
 (public.nsipa_scope() IN ('level1','level2') AND EXISTS (
 SELECT 1 FROM public.g2p_register_change_requests c WHERE c.internal_record_id=g2p_register_households.internal_record_id AND public.nsipa_proposal_visible(c.change_request_id)))
);
DROP POLICY IF EXISTS nsipa_proposal_read ON public.g2p_register_change_requests;
CREATE POLICY nsipa_proposal_read ON public.g2p_register_change_requests FOR SELECT TO nsipa_registry_scoped USING (public.nsipa_proposal_visible(change_request_id));
DROP POLICY IF EXISTS nsipa_proposal_new ON public.g2p_register_change_requests;
CREATE POLICY nsipa_proposal_new ON public.g2p_register_change_requests FOR INSERT TO nsipa_registry_scoped WITH CHECK (public.nsipa_proposal_target(internal_record_id,register_id));
DROP POLICY IF EXISTS nsipa_proposal_link ON public.g2p_register_change_requests;
CREATE POLICY nsipa_proposal_link ON public.g2p_register_change_requests FOR UPDATE TO nsipa_registry_scoped
USING (public.nsipa_scope()='proposer' AND public.nsipa_proposal_visible(change_request_id) AND awe_request_id IS NULL)
WITH CHECK (public.nsipa_proposal_target(internal_record_id,register_id) AND public.nsipa_proposal_visible(change_request_id) AND awe_request_id IS NOT NULL);
DROP POLICY IF EXISTS nsipa_proposal_read ON public.g2p_register_change_request_payloads;
CREATE POLICY nsipa_proposal_read ON public.g2p_register_change_request_payloads FOR SELECT TO nsipa_registry_scoped USING (public.nsipa_proposal_visible(change_request_id));
DROP POLICY IF EXISTS nsipa_proposal_new ON public.g2p_register_change_request_payloads;
CREATE POLICY nsipa_proposal_new ON public.g2p_register_change_request_payloads FOR INSERT TO nsipa_registry_scoped WITH CHECK (public.nsipa_proposal_payload_ok(change_request_id,change_payload::jsonb));
CREATE OR REPLACE FUNCTION public.nsipa_proposal_link_only() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
BEGIN
 IF public.nsipa_scope()='proposer' AND (
    (to_jsonb(OLD)-'awe_request_id'-'awe_request_status_summary')
    IS DISTINCT FROM (to_jsonb(NEW)-'awe_request_id'-'awe_request_status_summary')
    OR OLD.awe_request_id IS NOT NULL OR NEW.awe_request_id IS NULL
    OR COALESCE(NEW.awe_request_status_summary,'') NOT IN ('pending-stage1','in_review-stage1')) THEN
   RAISE EXCEPTION 'Only the initial independent review link may be set';
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS nsipa_proposal_link_only ON public.g2p_register_change_requests;
CREATE TRIGGER nsipa_proposal_link_only BEFORE UPDATE ON public.g2p_register_change_requests
FOR EACH ROW EXECUTE FUNCTION public.nsipa_proposal_link_only();
