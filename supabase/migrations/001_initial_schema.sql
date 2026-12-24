create extension if not exists vector with schema extensions;

create table public.documents (
 id uuid primary key default gen_random_uuid(), user_id uuid not null references auth.users(id) on delete cascade,
 filename text not null, original_filename text not null, file_type text not null check (file_type in ('pdf','docx','pptx','txt','md')),
 mime_type text not null, file_size bigint not null check (file_size > 0), storage_path text not null unique,
 content_hash text not null, status text not null default 'pending' check (status in ('pending','processing','completed','failed')),
 error_message text, page_count integer, chunk_count integer not null default 0, embedding_model text,
 processing_attempts integer not null default 0, created_at timestamptz not null default now(), updated_at timestamptz not null default now(), processed_at timestamptz,
 unique(user_id, content_hash)
);
create index documents_user_created_idx on public.documents(user_id, created_at desc);
create index documents_status_idx on public.documents(status);

create table public.document_chunks (
 id uuid primary key default gen_random_uuid(), document_id uuid not null references public.documents(id) on delete cascade,
 user_id uuid not null references auth.users(id) on delete cascade, chunk_index integer not null,
 content text not null, embedding extensions.vector(768) not null, token_count integer not null,
 page_number integer, slide_number integer, section_title text, metadata jsonb not null default '{}',
 search_vector tsvector generated always as (to_tsvector('english', content)) stored,
 created_at timestamptz not null default now(), unique(document_id, chunk_index)
);
create index chunks_user_document_idx on public.document_chunks(user_id, document_id, chunk_index);
create index chunks_fts_idx on public.document_chunks using gin(search_vector);
create index chunks_vector_idx on public.document_chunks using hnsw (embedding vector_cosine_ops);

create table public.conversations (
 id uuid primary key default gen_random_uuid(), user_id uuid not null references auth.users(id) on delete cascade,
 title text not null, created_at timestamptz not null default now(), updated_at timestamptz not null default now()
);
create index conversations_user_idx on public.conversations(user_id, updated_at desc);
create table public.conversation_documents (
 conversation_id uuid not null references public.conversations(id) on delete cascade,
 document_id uuid not null references public.documents(id) on delete cascade,
 user_id uuid not null references auth.users(id) on delete cascade, primary key(conversation_id, document_id)
);
create index conversation_documents_user_idx on public.conversation_documents(user_id);
create table public.messages (
 id uuid primary key default gen_random_uuid(), conversation_id uuid not null references public.conversations(id) on delete cascade,
 user_id uuid not null references auth.users(id) on delete cascade,
 role text not null check (role in ('user','assistant')), content text not null,
 citations jsonb not null default '[]', status text not null default 'completed', created_at timestamptz not null default now()
);
create index messages_conversation_idx on public.messages(conversation_id, created_at, id);
create table public.document_summaries (
 id uuid primary key default gen_random_uuid(), document_id uuid not null references public.documents(id) on delete cascade,
 user_id uuid not null references auth.users(id) on delete cascade, summary_type text not null,
 summary_content text not null, generation_model text not null, created_at timestamptz not null default now(),
 updated_at timestamptz not null default now(), unique(document_id, summary_type, generation_model)
);
create index summaries_user_idx on public.document_summaries(user_id, document_id);
create table public.processing_jobs (
 id uuid primary key default gen_random_uuid(), document_id uuid not null references public.documents(id) on delete cascade,
 user_id uuid not null references auth.users(id) on delete cascade,
 status text not null default 'pending' check (status in ('pending','processing','completed','failed')),
 attempt_count integer not null default 0, run_after timestamptz not null default now(),
 lease_until timestamptz, worker_id uuid, error_message text,
 created_at timestamptz not null default now(), updated_at timestamptz not null default now(),
 unique(document_id)
);
create index jobs_claim_idx on public.processing_jobs(status, run_after, lease_until);
create index jobs_user_idx on public.processing_jobs(user_id);

alter table public.documents enable row level security;
alter table public.document_chunks enable row level security;
alter table public.conversations enable row level security;
alter table public.conversation_documents enable row level security;
alter table public.messages enable row level security;
alter table public.document_summaries enable row level security;
alter table public.processing_jobs enable row level security;
create policy documents_owner on public.documents for all to authenticated using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));
create policy chunks_owner on public.document_chunks for all to authenticated using (user_id = (select auth.uid()) and exists(select 1 from public.documents d where d.id = document_id and d.user_id = (select auth.uid()))) with check (user_id = (select auth.uid()) and exists(select 1 from public.documents d where d.id = document_id and d.user_id = (select auth.uid())));
create policy conversations_owner on public.conversations for all to authenticated using (user_id = (select auth.uid())) with check (user_id = (select auth.uid()));
create policy conversation_documents_owner on public.conversation_documents for all to authenticated using (user_id = (select auth.uid()) and exists(select 1 from public.conversations c where c.id = conversation_id and c.user_id = (select auth.uid())) and exists(select 1 from public.documents d where d.id = document_id and d.user_id = (select auth.uid()))) with check (user_id = (select auth.uid()) and exists(select 1 from public.conversations c where c.id = conversation_id and c.user_id = (select auth.uid())) and exists(select 1 from public.documents d where d.id = document_id and d.user_id = (select auth.uid())));
create policy messages_owner on public.messages for all to authenticated using (user_id = (select auth.uid()) and exists(select 1 from public.conversations c where c.id = conversation_id and c.user_id = (select auth.uid()))) with check (user_id = (select auth.uid()) and exists(select 1 from public.conversations c where c.id = conversation_id and c.user_id = (select auth.uid())));
create policy summaries_owner on public.document_summaries for all to authenticated using (user_id = (select auth.uid()) and exists(select 1 from public.documents d where d.id = document_id and d.user_id = (select auth.uid()))) with check (user_id = (select auth.uid()) and exists(select 1 from public.documents d where d.id = document_id and d.user_id = (select auth.uid())));
create policy jobs_owner on public.processing_jobs for select to authenticated using (user_id = (select auth.uid()));

insert into storage.buckets(id, name, public) values ('documents','documents',false) on conflict(id) do nothing;
create policy storage_owner_read on storage.objects for select to authenticated using (bucket_id = 'documents' and (storage.foldername(name))[1] = (select auth.uid())::text);

create or replace function public.claim_processing_job(p_worker_id uuid, p_max_attempts integer default 3)
returns setof public.processing_jobs language plpgsql security definer set search_path = '' as $$
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 update public.processing_jobs set status='failed', error_message='Processing lease expired after maximum attempts', lease_until=null, worker_id=null, updated_at=now()
 where status='processing' and lease_until<now() and attempt_count >= p_max_attempts;
 update public.documents d set status='failed', error_message='Processing lease expired after maximum attempts', updated_at=now()
 from public.processing_jobs j where j.document_id=d.id and j.status='failed' and d.status='processing';
 return query update public.processing_jobs j set status='processing', attempt_count=j.attempt_count+1,
  worker_id=p_worker_id, lease_until=now()+interval '1 hour', updated_at=now()
 where j.id=(select id from public.processing_jobs where
  ((status='pending' and run_after<=now()) or (status='processing' and lease_until<now()))
  and attempt_count < p_max_attempts order by run_after, created_at for update skip locked limit 1)
 returning j.*;
end $$;
revoke all on function public.claim_processing_job(uuid,integer) from public, anon, authenticated;
grant execute on function public.claim_processing_job(uuid,integer) to service_role;

create or replace function public.complete_processing_job(p_job_id uuid, p_worker_id uuid, p_chunks jsonb, p_model text)
returns boolean language plpgsql security definer set search_path = '' as $$
declare j public.processing_jobs%rowtype; c jsonb;
begin
 if auth.role() <> 'service_role' then raise exception 'service role required'; end if;
 select * into j from public.processing_jobs where id=p_job_id and worker_id=p_worker_id and status='processing' and lease_until>now() for update;
 if not found then return false; end if;
 perform 1 from public.documents where id=j.document_id and user_id=j.user_id for update;
 if not found then return false; end if;
 delete from public.document_chunks where document_id=j.document_id;
 for c in select * from jsonb_array_elements(p_chunks) loop
  insert into public.document_chunks(document_id,user_id,chunk_index,content,embedding,token_count,page_number,slide_number,section_title,metadata)
  values(j.document_id,j.user_id,(c->>'chunk_index')::integer,c->>'content',(c->>'embedding')::extensions.vector,
   (c->>'token_count')::integer,(c->>'page_number')::integer,(c->>'slide_number')::integer,c->>'section_title',coalesce(c->'metadata','{}'::jsonb));
 end loop;
 update public.documents set status='completed',chunk_count=jsonb_array_length(p_chunks),embedding_model=p_model,processed_at=now(),updated_at=now(),error_message=null where id=j.document_id;
 update public.processing_jobs set status='completed',lease_until=null,worker_id=null,updated_at=now() where id=j.id;
 return true;
end $$;
revoke all on function public.complete_processing_job(uuid,uuid,jsonb,text) from public, anon, authenticated;
grant execute on function public.complete_processing_job(uuid,uuid,jsonb,text) to service_role;
