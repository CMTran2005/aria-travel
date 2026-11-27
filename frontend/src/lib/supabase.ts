import { createClient, SupabaseClient } from "@supabase/supabase-js";

const supabaseUrl = (process.env.NEXT_PUBLIC_SUPABASE_URL || "").trim();
const supabaseAnonKey = (process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY || "").trim();

export const isSupabaseConfigured: boolean = Boolean(
  supabaseUrl &&
    supabaseAnonKey &&
    (supabaseUrl.startsWith("http://") || supabaseUrl.startsWith("https://")) &&
    !supabaseUrl.includes("your-project-id") &&
    !supabaseAnonKey.includes("your-")
);

function createOfflineSupabaseStub(): SupabaseClient {
  const noopChannel = {
    on: () => noopChannel,
    subscribe: () => noopChannel,
    unsubscribe: async () => "ok",
  };

  const noopQuery: any = {
    select: () => noopQuery,
    insert: () => noopQuery,
    update: () => noopQuery,
    upsert: () => noopQuery,
    delete: () => noopQuery,
    eq: () => noopQuery,
    in: () => noopQuery,
    order: () => noopQuery,
    limit: () => noopQuery,
    single: async () => ({ data: null, error: null }),
    then: (resolve: (value: { data: any[]; error: null }) => void) =>
      Promise.resolve({ data: [], error: null }).then(resolve),
  };

  const stub = {
    auth: {
      getUser: async () => ({ data: { user: null }, error: null }),
      getSession: async () => ({ data: { session: null }, error: null }),
      onAuthStateChange: () => ({
        data: {
          subscription: {
            unsubscribe: () => {},
          },
        },
      }),
      signInWithPassword: async () => ({
        data: { user: null, session: null },
        error: new Error("Supabase chưa được cấu hình (chế độ ngoại tuyến)."),
      }),
      signUp: async () => ({
        data: { user: null, session: null },
        error: new Error("Supabase chưa được cấu hình (chế độ ngoại tuyến)."),
      }),
      signOut: async () => ({ error: null }),
    },
    from: () => noopQuery,
    rpc: async () => ({ data: null, error: null }),
    channel: () => noopChannel,
    removeChannel: async () => "ok",
  };

  return stub as unknown as SupabaseClient;
}

export const supabase: SupabaseClient = isSupabaseConfigured
  ? createClient(supabaseUrl, supabaseAnonKey)
  : createOfflineSupabaseStub();
