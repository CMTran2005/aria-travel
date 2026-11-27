-- ARIA v2 Migration: Multi-Objective Optimization, Hybrid AI Recommender (pgvector 384-dim),
-- Real-time Adaptive Replanning, Agentic Travel Copilot & 34 Provinces (2025) Schema.

-- 1. Enable required extensions
CREATE EXTENSION IF NOT EXISTS postgis;
CREATE EXTENSION IF NOT EXISTS vector;

-- 2. Auto-create profile row when a new auth user signs up (fixes trips_user_id_fkey errors)
CREATE OR REPLACE FUNCTION public.handle_new_user()
RETURNS TRIGGER
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public
AS $$
BEGIN
  INSERT INTO public.profiles (id, display_name, preferences)
  VALUES (
    NEW.id,
    COALESCE(
      NULLIF(NEW.raw_user_meta_data ->> 'display_name', ''),
      NULLIF(NEW.raw_user_meta_data ->> 'full_name', ''),
      NULLIF(split_part(COALESCE(NEW.email, ''), '@', 1), ''),
      'Traveler'
    ),
    '{}'::jsonb
  )
  ON CONFLICT (id) DO NOTHING;
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS on_auth_user_created ON auth.users;
CREATE TRIGGER on_auth_user_created
  AFTER INSERT ON auth.users
  FOR EACH ROW
  EXECUTE FUNCTION public.handle_new_user();

-- Backfill any existing auth.users missing from profiles
INSERT INTO public.profiles (id, display_name, preferences)
SELECT
  u.id,
  COALESCE(
    NULLIF(u.raw_user_meta_data ->> 'display_name', ''),
    NULLIF(u.raw_user_meta_data ->> 'full_name', ''),
    NULLIF(split_part(COALESCE(u.email, ''), '@', 1), ''),
    'Traveler'
  ),
  '{}'::jsonb
FROM auth.users u
LEFT JOIN public.profiles p ON p.id = u.id
WHERE p.id IS NULL
ON CONFLICT (id) DO NOTHING;

-- 3. Upgrade `pois` table
-- Re-point any itinerary_items referencing duplicate external_id rows before deduplicating
UPDATE public.itinerary_items ii
SET poi_id = keeper.min_id
FROM (
  SELECT external_id, MIN(id) AS min_id
  FROM public.pois
  WHERE external_id IS NOT NULL
  GROUP BY external_id
  HAVING COUNT(*) > 1
) keeper
JOIN public.pois dup
  ON dup.external_id = keeper.external_id
 AND dup.id <> keeper.min_id
WHERE ii.poi_id = dup.id;

-- Deduplicate any existing duplicate external_id rows before adding UNIQUE constraint
DELETE FROM public.pois a
USING public.pois b
WHERE a.id > b.id
  AND a.external_id IS NOT NULL
  AND a.external_id = b.external_id;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'pois_external_id_unique'
      AND conrelid = 'public.pois'::regclass
  ) THEN
    ALTER TABLE public.pois
      ADD CONSTRAINT pois_external_id_unique UNIQUE (external_id);
  END IF;
END $$;

ALTER TABLE public.pois
  ADD COLUMN IF NOT EXISTS sub_area TEXT,
  ADD COLUMN IF NOT EXISTS indoor_outdoor TEXT DEFAULT 'both',
  ADD COLUMN IF NOT EXISTS best_time_slots TEXT[] DEFAULT ARRAY['morning', 'afternoon']::TEXT[],
  ADD COLUMN IF NOT EXISTS description_vi TEXT,
  ADD COLUMN IF NOT EXISTS embedding vector(384),
  ADD COLUMN IF NOT EXISTS is_meal_spot BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS price_tier SMALLINT DEFAULT 2;

DO $$
BEGIN
  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'pois_indoor_outdoor_check'
      AND conrelid = 'public.pois'::regclass
  ) THEN
    ALTER TABLE public.pois
      ADD CONSTRAINT pois_indoor_outdoor_check
      CHECK (indoor_outdoor IN ('indoor', 'outdoor', 'both'));
  END IF;

  IF NOT EXISTS (
    SELECT 1 FROM pg_constraint
    WHERE conname = 'pois_price_tier_check'
      AND conrelid = 'public.pois'::regclass
  ) THEN
    ALTER TABLE public.pois
      ADD CONSTRAINT pois_price_tier_check
      CHECK (price_tier BETWEEN 1 AND 4);
  END IF;
END $$;

CREATE INDEX IF NOT EXISTS pois_city_idx ON public.pois (city);
CREATE INDEX IF NOT EXISTS pois_city_sub_area_idx ON public.pois (city, sub_area);
CREATE INDEX IF NOT EXISTS pois_embedding_hnsw_idx
  ON public.pois USING hnsw (embedding vector_cosine_ops);

-- Semantic retrieval RPC using pgvector cosine similarity
CREATE OR REPLACE FUNCTION public.match_pois_semantic(
  query_embedding vector(384),
  target_city TEXT,
  match_count INT DEFAULT 30,
  target_sub_area TEXT DEFAULT NULL
)
RETURNS TABLE (
  id INT,
  name TEXT,
  category TEXT,
  address TEXT,
  city TEXT,
  sub_area TEXT,
  latitude DOUBLE PRECISION,
  longitude DOUBLE PRECISION,
  opening_hours JSONB,
  avg_duration_minutes INT,
  avg_cost_usd DECIMAL(8,2),
  rating DECIMAL(3,2),
  tags TEXT[],
  indoor_outdoor TEXT,
  best_time_slots TEXT[],
  description_vi TEXT,
  is_meal_spot BOOLEAN,
  price_tier SMALLINT,
  source TEXT,
  external_id TEXT,
  similarity DOUBLE PRECISION
)
LANGUAGE SQL
STABLE
AS $$
  SELECT
    p.id,
    p.name,
    p.category,
    p.address,
    p.city,
    p.sub_area,
    ST_Y(p.location::geometry) AS latitude,
    ST_X(p.location::geometry) AS longitude,
    p.opening_hours,
    p.avg_duration_minutes,
    p.avg_cost_usd,
    p.rating,
    p.tags,
    p.indoor_outdoor,
    p.best_time_slots,
    p.description_vi,
    p.is_meal_spot,
    p.price_tier,
    p.source,
    p.external_id,
    CASE
      WHEN p.embedding IS NOT NULL AND query_embedding IS NOT NULL
      THEN 1.0 - (p.embedding <=> query_embedding)
      ELSE 0.5
    END AS similarity
  FROM public.pois p
  WHERE (target_city IS NULL OR target_city = '' OR p.city = target_city)
    AND (target_sub_area IS NULL OR target_sub_area = '' OR p.sub_area ILIKE target_sub_area)
  ORDER BY
    p.embedding <=> query_embedding ASC NULLS LAST,
    p.rating DESC NULLS LAST
  LIMIT GREATEST(1, LEAST(match_count, 200));
$$;

-- 4. Upgrade `trips` and `itinerary_items` tables
ALTER TABLE public.trips
  ADD COLUMN IF NOT EXISTS pareto_solutions JSONB,
  ADD COLUMN IF NOT EXISTS selected_solution_id TEXT,
  ADD COLUMN IF NOT EXISTS objective_weights JSONB,
  ADD COLUMN IF NOT EXISTS objective_metrics JSONB;

CREATE OR REPLACE FUNCTION public.set_trips_updated_at()
RETURNS TRIGGER
LANGUAGE plpgsql
AS $$
BEGIN
  NEW.updated_at = NOW();
  RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trips_set_updated_at ON public.trips;
CREATE TRIGGER trips_set_updated_at
  BEFORE UPDATE ON public.trips
  FOR EACH ROW
  EXECUTE FUNCTION public.set_trips_updated_at();

ALTER TABLE public.itinerary_items
  ADD COLUMN IF NOT EXISTS is_locked BOOLEAN DEFAULT FALSE,
  ADD COLUMN IF NOT EXISTS actual_start TIME,
  ADD COLUMN IF NOT EXISTS actual_end TIME,
  ADD COLUMN IF NOT EXISTS ai_score DECIMAL(4,2),
  ADD COLUMN IF NOT EXISTS ai_reason TEXT,
  ADD COLUMN IF NOT EXISTS travel_distance_meters INT DEFAULT 0;

CREATE INDEX IF NOT EXISTS itinerary_days_trip_idx ON public.itinerary_days (trip_id, day_number);
CREATE INDEX IF NOT EXISTS itinerary_items_day_idx ON public.itinerary_items (day_id, visit_order);

-- 5. User POI Interactions table (feeds personalized hybrid recommender)
CREATE TABLE IF NOT EXISTS public.user_poi_interactions (
  id SERIAL PRIMARY KEY,
  user_id UUID REFERENCES public.profiles(id) ON DELETE CASCADE,
  poi_id INT REFERENCES public.pois(id) ON DELETE CASCADE,
  trip_id UUID REFERENCES public.trips(id) ON DELETE SET NULL,
  action TEXT NOT NULL CHECK (action IN ('liked', 'visited', 'skipped', 'removed', 'added', 'locked')),
  weight DECIMAL(4,2) DEFAULT 1.0,
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS user_poi_interactions_user_idx
  ON public.user_poi_interactions (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS user_poi_interactions_poi_idx
  ON public.user_poi_interactions (poi_id);

-- 6. AI Travel Copilot conversation history & Human-in-the-loop proposals
CREATE TABLE IF NOT EXISTS public.copilot_messages (
  id SERIAL PRIMARY KEY,
  trip_id UUID REFERENCES public.trips(id) ON DELETE CASCADE,
  role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
  content TEXT NOT NULL,
  tool_calls JSONB,
  proposed_diff JSONB,
  status TEXT DEFAULT 'info' CHECK (status IN ('pending', 'applied', 'rejected', 'info')),
  created_at TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS copilot_messages_trip_idx
  ON public.copilot_messages (trip_id, created_at ASC);

-- 7. Enable Supabase Realtime publication for `trips` and `replanning_events`
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_publication WHERE pubname = 'supabase_realtime') THEN
    IF NOT EXISTS (
      SELECT 1 FROM pg_publication_tables
      WHERE pubname = 'supabase_realtime' AND schemaname = 'public' AND tablename = 'trips'
    ) THEN
      ALTER PUBLICATION supabase_realtime ADD TABLE public.trips;
    END IF;

    IF NOT EXISTS (
      SELECT 1 FROM pg_publication_tables
      WHERE pubname = 'supabase_realtime' AND schemaname = 'public' AND tablename = 'replanning_events'
    ) THEN
      ALTER PUBLICATION supabase_realtime ADD TABLE public.replanning_events;
    END IF;
  END IF;
END $$;
