export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export interface Profile {
  name: string;
  address: string;
  city: string;
  latitude: number | null;
  longitude: number | null;
  diet: Diet;
  allergens: string[];
  default_budget: number;
  preferences: string;
  version: number;
}

export interface RestaurantPart {
  restaurant_id: string;
  name: string | null;
  subtotal: number;
  delivery_fee: number;
  eta_minutes?: number | null;
  is_open?: boolean | null;
}

export interface CartLine {
  restaurant_id?: string;
  restaurant_name?: string;
  dish_id: string;
  name: string;
  unit_price: number;
  quantity: number;
  line_total: number;
  diet: string;
  jain_friendly: boolean | null;
  spice_level: number | null;
  allergens: string[] | null;
  for_names?: string | null;
}

export interface Warning { code: string; message: string; dish_id?: string }

export interface Cart {
  cart_version: number;
  restaurant: { restaurant_id: string; name: string; city?: string } | null;
  restaurants?: RestaurantPart[];
  multi_restaurant?: boolean;
  items: CartLine[];
  item_count: number;
  subtotal: number;
  delivery_fee: number;
  platform_fee: number;
  total: number;
  estimated_delivery_minutes: number | null;
  budget_limit: number | null;
  requires_high_value_ack: boolean;
  applied_diet?: string;
  applied_allergens?: string[];
  warnings: Warning[];
  is_empty: boolean;
}

export interface Preview {
  confirmation_id: string;
  restaurant: { restaurant_id: string; name: string };
  restaurants?: RestaurantPart[];
  multi_restaurant?: boolean;
  items: CartLine[];
  subtotal: number;
  delivery_fee: number;
  platform_fee: number;
  total: number;
  estimated_delivery_minutes: number;
  expires_at: string;
  requires_high_value_ack: boolean;
  high_value_threshold: number;
}

export interface StatusChange { from: string | null; to: string; at: string; reason: string }

export interface Order {
  order_id: string;
  status: string;
  restaurant: { restaurant_id: string; name: string | null };
  restaurants?: RestaurantPart[];
  items: { dish_id: string; name: string; unit_price: number; quantity: number; line_total: number;
    restaurant_id?: string; restaurant_name?: string }[];
  subtotal: number;
  delivery_fee: number;
  platform_fee: number;
  total: number;
  placed_at: string;
  eta_minutes: number;
  estimated_delivery_at: string;
  cancellable: boolean;
  status_history: StatusChange[];
}

export interface Option {
  dish_id: string;
  name: string;
  price: number;
  spice_level: number | null;
  diet: string;
  restaurant_name: string;
  eta_minutes: number;
}

export interface TraceStep {
  tool: string;
  label: string;
  args: Record<string, unknown>;
  status: "running" | "ok" | "error";
  summary?: string;
  error_code?: string | null;
  duration_ms?: number;
}

export interface GroupItem {
  item_id: number; participant_name: string; dish_id: string; name: string; unit_price: number;
  quantity: number; line_total: number; diet: string; allergens: string[]; mine: boolean;
}

export interface Group {
  code: string; title: string; status: "OPEN" | "CHECKED_OUT" | "CANCELLED"; is_open: boolean; expires_at: string;
  host_name: string; is_host: boolean; share_url: string;
  restaurant: { restaurant_id: string; name: string; city: string; cuisines: string[]; is_open: boolean };
  items: GroupItem[]; participants: { name: string; item_count: number }[]; item_count: number; subtotal: number;
}

export interface MenuDish {
  dish_id: string; name: string; price: number; diet: string; jain_friendly: boolean | null; spice_level: number | null;
  allergens: string[] | null; course: string; eligible: boolean; ineligible_reasons: { code: string; message: string }[];
}

export interface Suggestions {
  time_slot: string; time_label: string; local_time: string; city: string; headline: string;
  weather: { condition: string; temperature_c: number | null; source: string } | null;
  suggestions: (Option & { reason: string; course: string })[]; prompts: string[];
}

export type Card =
  | { type: "preview"; data: Preview }
  | { type: "options"; data: Option[] }
  | { type: "order"; data: Order }
  | { type: "group"; data: Group };

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  trace: TraceStep[];
  cards: Card[];
  streaming?: boolean;
  error?: string;
}

export type GenieEvent =
  | { type: "conversation"; conversation_id: string }
  | ({ type: "tool_start" } & TraceStep)
  | ({ type: "tool_end"; result?: unknown } & TraceStep)
  | { type: "card"; card: Card["type"]; data: Card["data"] }
  | { type: "token"; text: string }
  | { type: "cart"; data: Cart }
  | { type: "done"; conversation_id: string; awaiting: string | null; reply: string; lang?: "en" | "hinglish";
      pending_confirmation: { id: string; total: number; requires_hv: boolean } | null;
      cards?: { type: string; data: unknown }[]; cart?: Cart | null }
  | { type: "error"; message: string };
