-- Apply after 003_shared_workspace.sql. Adds bounded, retryable chunk writes.
-- Existing documents and chunks are preserved; only a claimed processing job may reset its own chunks.

create or replace function public.reset_processing_chunks(p_job_id uuid, p_worker_id uuid)
returns boolean language plpgsql security definer set search_path = '' as $$
declare j public.processing_jobs%rowtype;
begin
 if auth.role() is distinct from 'service_role' then raise exception 'service role required'; end if;
 select * into j from public.processing_jobs
 where id=p_job_id and worker_id=p_worker_id and status='processing' and lease_until>now() for update;
 if not found then return false; end if;
 perform 1 from public.documents where id=j.document_id and status='processing' for update;
 if not found then return false; end if;
 delete from public.document_chunks where document_id=j.document_id;
 update public.processing_jobs set lease_until=now()+interval '1 hour', updated_at=now() where id=j.id;
 return true;
end $$;
revoke all on function public.reset_processing_chunks(uuid,uuid) from public,anon,authenticated;
grant execute on function public.reset_processing_chunks(uuid,uuid) to service_role;

create or replace function public.append_processing_chunks(p_job_id uuid,p_worker_id uuid,p_chunks jsonb)
returns boolean language plpgsql security definer set search_path = '' as $$
declare j public.processing_jobs%rowtype; c jsonb;
begin
 if auth.role() is distinct from 'service_role' then raise exception 'service role required'; end if;
 select * into j from public.processing_jobs
 where id=p_job_id and worker_id=p_worker_id and status='processing' and lease_until>now() for update;
 if not found then return false; end if;
 perform 1 from public.documents where id=j.document_id and status='processing' for update;
 if not found then return false; end if;
 for c in select * from jsonb_array_elements(p_chunks) loop
  insert into public.document_chunks(document_id,user_id,chunk_index,content,embedding,token_count,page_number,slide_number,section_title,metadata)
  values(j.document_id,null,(c->>'chunk_index')::integer,c->>'content',(c->>'embedding')::extensions.vector,
   (c->>'token_count')::integer,(c->>'page_number')::integer,(c->>'slide_number')::integer,c->>'section_title',coalesce(c->'metadata','{}'::jsonb));
 end loop;
 update public.processing_jobs set lease_until=now()+interval '1 hour', updated_at=now() where id=j.id;
 return true;
end $$;
revoke all on function public.append_processing_chunks(uuid,uuid,jsonb) from public,anon,authenticated;
grant execute on function public.append_processing_chunks(uuid,uuid,jsonb) to service_role;

create or replace function public.finish_processing_job(p_job_id uuid,p_worker_id uuid,p_count integer,p_model text)
returns boolean language plpgsql security definer set search_path = '' as $$
declare j public.processing_jobs%rowtype; actual_count integer;
begin
 if auth.role() is distinct from 'service_role' then raise exception 'service role required'; end if;
 select * into j from public.processing_jobs
 where id=p_job_id and worker_id=p_worker_id and status='processing' and lease_until>now() for update;
 if not found then return false; end if;
 perform 1 from public.documents where id=j.document_id and status='processing' for update;
 if not found then return false; end if;
 select count(*) into actual_count from public.document_chunks where document_id=j.document_id;
 if p_count<1 or actual_count<>p_count then raise exception 'incomplete document index: expected %, found %',p_count,actual_count; end if;
 update public.documents set status='completed',processing_stage=null,chunk_count=actual_count,
  embedding_model=p_model,processed_at=now(),updated_at=now(),error_message=null where id=j.document_id;
 update public.processing_jobs set status='completed',lease_until=null,worker_id=null,updated_at=now() where id=j.id;
 return true;
end $$;
revoke all on function public.finish_processing_job(uuid,uuid,integer,text) from public,anon,authenticated;
grant execute on function public.finish_processing_job(uuid,uuid,integer,text) to service_role;

-- Selecting many ready documents is supported; retrieval still returns a bounded top K.
create or replace function public.set_workspace_documents(p_conversation_id uuid,p_document_ids uuid[])
returns void language plpgsql security definer set search_path = '' as $$
begin
 if auth.role() is distinct from 'service_role' then raise exception 'service role required'; end if;
 if not exists(select 1 from public.conversations where id=p_conversation_id) then raise exception 'conversation not found'; end if;
 if exists(select 1 from unnest(p_document_ids) x where not exists(select 1 from public.documents d where d.id=x and d.status='completed')) then raise exception 'document is not ready'; end if;
 delete from public.conversation_documents where conversation_id=p_conversation_id;
 insert into public.conversation_documents(conversation_id,document_id,user_id)
 select p_conversation_id,x,null from (select distinct unnest(p_document_ids) x) chosen;
end $$;
revoke all on function public.set_workspace_documents(uuid,uuid[]) from public,anon,authenticated;
grant execute on function public.set_workspace_documents(uuid,uuid[]) to service_role;
