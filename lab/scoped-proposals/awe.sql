CREATE TABLE IF NOT EXISTS nsipa_security.proposal_grant (
    subject text PRIMARY KEY, household_id text NOT NULL, register_id text NOT NULL,
    first_subject text NOT NULL, second_subject text NOT NULL,
    first_login text NOT NULL, second_login text NOT NULL, expires_at timestamptz NOT NULL,
    CHECK (subject <> first_subject AND subject <> second_subject AND first_subject <> second_subject),
    CHECK (first_login <> second_login)
);
REVOKE ALL ON nsipa_security.proposal_grant FROM PUBLIC, nsipa_awe_scoped;
CREATE OR REPLACE FUNCTION public.nsipa_awe_proposal_target(h text,r text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT current_setting('nsipa.role',true)='proposer' AND EXISTS (
 SELECT 1 FROM nsipa_security.proposal_grant g WHERE g.subject=current_setting('nsipa.sub',true)
 AND g.household_id=h AND g.register_id=r AND g.expires_at>now())
$$;
CREATE OR REPLACE FUNCTION public.nsipa_awe_proposal_visible(p text) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
 SELECT EXISTS (SELECT 1 FROM public.approval_request r JOIN nsipa_security.proposal_grant g
 ON r.requester=g.subject AND r.context->>'household_id'=g.household_id
 AND r.context->>'register_id'=g.register_id WHERE r.id::text=p
 AND r.artifact_type='registry.change_request' AND r.policy_key='registry.change_request.household'
 AND r.context->>'change_request_id'=r.artifact_id::text AND (
 (current_setting('nsipa.role',true)='proposer' AND g.subject=current_setting('nsipa.sub',true) AND g.expires_at>now())
 OR (r.status IN ('pending','in_review') AND EXISTS (SELECT 1 FROM public.approval_task t
 WHERE t.request_id=r.id AND t.stage_order=r.current_stage_order AND t.status IN ('open','claimed')
 AND ((current_setting('nsipa.role',true)='level1' AND t.stage_order=1 AND t.assignee=g.first_login AND g.first_subject=current_setting('nsipa.sub',true))
 OR (current_setting('nsipa.role',true)='level2' AND t.stage_order=2 AND t.assignee=g.second_login AND g.second_subject=current_setting('nsipa.sub',true)))))))
$$;
DO $migration$
DECLARE src text; needle text := 'NOT r.artifact_type LIKE ''registry.%'' OR';
BEGIN
 src := pg_get_functiondef('public.nsipa_awe_visible_request(text)'::regprocedure);
 IF position('public.nsipa_awe_proposal_visible(p_id)' in src)=0 THEN
  IF position(needle in src)=0 THEN RAISE EXCEPTION 'Unsupported Registry visibility baseline'; END IF;
  EXECUTE replace(src,needle,'public.nsipa_awe_proposal_visible(p_id) OR (current_setting(''nsipa.role'',true) IS DISTINCT FROM ''proposer'' AND NOT r.artifact_type LIKE ''registry.%'') OR');
 END IF;
END $migration$;
