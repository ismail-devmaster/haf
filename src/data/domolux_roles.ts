import type { HomeAssistant } from "../types";

export enum DomoluxRole {
  FATHER = "father",
  USER = "user",
}

export interface DomoluxRoleGetResult {
  user_id: string;
  role: string;
  is_father: boolean;
  father_assigned: boolean;
}

export interface EntityPermissionRule {
  rule_id: string;
  target_type: "entity" | "device" | "area";
  target_id: string;
  access_level: "none" | "read" | "control";
}

export interface ViewPermissionRule {
  view_path: string;
  effect: "allow" | "deny";
  access_level?: "none" | "read" | "control";
}

export interface DeviceChannel {
  entity_id: string;
  name: string;
  domain: string;
  icon?: string;
  capabilities: ("read" | "control")[];
}

export interface HouseholdDevice {
  device_id: string;
  target_id: string;
  target_type: "device" | "entity";
  name: string;
  area_id?: string | null;
  area_name?: string | null;
  domain: string;
  icon?: string;
  entity_count: number;
  is_multi_entity: boolean;
  capabilities: ("read" | "control")[];
  channels: DeviceChannel[];
  primary_entity_id?: string | null;
  entities?: string[];
}

export interface DashboardViewSummary {
  view_id: string;
  view_path: string;
  title: string;
  icon?: string;
  entities: string[];
}

export interface DashboardSummary {
  dashboard_id: string;
  title: string;
  url_path: string;
  views: DashboardViewSummary[];
}

export interface HouseholdCatalogResult {
  devices: HouseholdDevice[];
  household_devices: HouseholdDevice[];
  entities: any[];
  dashboards: DashboardSummary[];
}

export interface UserPermissionSet {
  user_id: string;
  default_access_level: "none" | "read" | "control";
  entity_rules: Record<string, EntityPermissionRule>;
  view_rules: Record<string, ViewPermissionRule>;
}

export interface EvaluationResult {
  user_id: string;
  target_id?: string;
  view_path?: string;
  access_level?: string;
  effect?: string;
  granted?: boolean;
  allowed?: boolean;
  matching_rule_type?: string;
  matching_rule_id?: string | null;
}

export interface DomoluxRoleInfo {
  userId: string | null;
  role: DomoluxRole;
  isFather: boolean;
  isAdmin: boolean;
  isOwner: boolean;
  hasNoDomoluxRole: boolean;
  fatherAssigned: boolean;
  available: boolean;
}

/**
 * Fetch Domolux role status for the currently authenticated Home Assistant user.
 *
 * SECURITY & IDENTITY GUARANTEES:
 * 1. Uses authenticated identity strictly from `hass.user.id`.
 * 2. NEVER infers role from username or display name.
 * 3. Queries backend WebSocket endpoint `domolux/role/get`.
 * 4. Fails safe if integration is unavailable, disconnected, or backend errors occur.
 * 5. Strictly enforces non-admin requirement: if user is admin/owner, isFather is false.
 */
export async function getDomoluxRole(
  hass: HomeAssistant
): Promise<DomoluxRoleInfo> {
  const user = hass?.user;
  const userId = user?.id || null;
  const isAdmin = Boolean(user?.is_admin);
  const isOwner = Boolean(user?.is_owner);

  if (!userId || !hass?.connection || typeof hass?.callWS !== "function") {
    return {
      userId,
      role: DomoluxRole.USER,
      isFather: false,
      isAdmin,
      isOwner,
      hasNoDomoluxRole: true,
      fatherAssigned: false,
      available: false,
    };
  }

  try {
    const result = (await hass.callWS({
      type: "domolux/role/get",
    })) as DomoluxRoleGetResult;

    // Security Invariant: Father role can NEVER belong to an Admin or Owner user.
    // If backend reports is_father: true but HA frontend user has is_admin / is_owner,
    // client fail-closed check forces isFather to false.
    const isFather = Boolean(result?.is_father) && !isAdmin && !isOwner;
    const role = isFather ? DomoluxRole.FATHER : DomoluxRole.USER;

    return {
      userId,
      role,
      isFather,
      isAdmin,
      isOwner,
      hasNoDomoluxRole: !isFather,
      fatherAssigned: Boolean(result?.father_assigned),
      available: true,
    };
  } catch (_err) {
    // Graceful fallback when domolux_roles integration is unavailable or throws error
    return {
      userId,
      role: DomoluxRole.USER,
      isFather: false,
      isAdmin,
      isOwner,
      hasNoDomoluxRole: true,
      fatherAssigned: false,
      available: false,
    };
  }
}

/**
 * Check if the current authenticated user is an Administrator in Home Assistant.
 */
export function isAdminUser(hass: HomeAssistant): boolean {
  return Boolean(hass?.user?.is_admin);
}

/**
 * Check if the current authenticated user is an Owner in Home Assistant.
 */
export function isOwnerUser(hass: HomeAssistant): boolean {
  return Boolean(hass?.user?.is_owner);
}

/**
 * Check if the current user is active Father (must NOT be admin/owner).
 */
export function isFatherUser(
  hass: HomeAssistant,
  roleInfo?: DomoluxRoleInfo
): boolean {
  if (isAdminUser(hass) || isOwnerUser(hass)) {
    return false;
  }
  if (roleInfo) {
    return roleInfo.isFather;
  }
  return false;
}

/**
 * Check if current user has no special Domolux role (standard user).
 */
export function hasNoDomoluxRole(roleInfo?: DomoluxRoleInfo): boolean {
  if (!roleInfo) {
    return true;
  }
  return !roleInfo.isFather;
}

/**
 * Subscribe to real-time Domolux role changes on the event bus.
 * Handles role updates without requiring client-side assumptions.
 */
export function subscribeDomoluxRole(
  hass: HomeAssistant,
  callback: (roleInfo: DomoluxRoleInfo) => void
): () => void {
  let unsub: (() => void) | undefined;
  let unsubscribed = false;

  const update = async () => {
    const roleInfo = await getDomoluxRole(hass);
    if (!unsubscribed) {
      callback(roleInfo);
    }
  };

  if (
    hass?.connection &&
    typeof hass.connection.subscribeEvents === "function"
  ) {
    const res = hass.connection.subscribeEvents((_event: any) => {
      if (!unsubscribed) {
        update();
      }
    }, "domolux_role_changed");
    if (res && typeof (res as any).then === "function") {
      (res as any)
        .then((unsubFunc: any) => {
          if (unsubscribed) {
            if (typeof unsubFunc === "function") {
              unsubFunc();
            }
            return;
          }
          unsub = unsubFunc;
        })
        .catch(() => {
          // Ignore subscription errors
        });
    } else if (typeof res === "function") {
      unsub = res;
    }
  }

  // Initial fetch
  update();

  return () => {
    if (unsubscribed) {
      return;
    }
    unsubscribed = true;
    if (unsub) {
      const fn = unsub;
      unsub = undefined;
      fn();
    }
  };
}

export interface MyViewsResult {
  user_id: string;
  all_views_allowed: boolean;
  default_access_level: "none" | "read" | "control";
  view_rules: Record<string, "allow" | "deny">;
}

/**
 * Fetch view permissions for the currently authenticated user.
 */
export async function getMyViewPermissions(
  hass: HomeAssistant
): Promise<MyViewsResult> {
  const userId = hass?.user?.id || "";

  if (!userId || !hass?.connection || typeof hass?.callWS !== "function") {
    return {
      user_id: userId,
      all_views_allowed: false,
      default_access_level: "none",
      view_rules: {},
    };
  }

  try {
    const result = (await hass.callWS({
      type: "domolux/permission/my_views",
    })) as MyViewsResult;
    return result;
  } catch (_err) {
    return {
      user_id: userId,
      all_views_allowed: false,
      default_access_level: "none",
      view_rules: {},
    };
  }
}

/**
 * Subscribe to real-time permission updates on the Home Assistant bus.
 */
export function subscribeMyViewPermissions(
  hass: HomeAssistant,
  callback: (myViews: MyViewsResult) => void
): () => void {
  let unsub: (() => void) | undefined;
  let unsubscribed = false;

  const update = async () => {
    const myViews = await getMyViewPermissions(hass);
    if (!unsubscribed) {
      callback(myViews);
    }
  };

  if (
    hass?.connection &&
    typeof hass.connection.subscribeEvents === "function"
  ) {
    const res = hass.connection.subscribeEvents((event: any) => {
      if (unsubscribed) {
        return;
      }
      const targetUserId = event?.data?.user_id;
      const currentUserId = hass?.user?.id;
      if (!targetUserId || targetUserId === currentUserId) {
        update();
      }
    }, "domolux_permissions_updated");
    if (res && typeof (res as any).then === "function") {
      (res as any)
        .then((unsubFunc: any) => {
          if (unsubscribed) {
            if (typeof unsubFunc === "function") {
              unsubFunc();
            }
            return;
          }
          unsub = unsubFunc;
        })
        .catch(() => {
          // Ignore subscription errors
        });
    } else if (typeof res === "function") {
      unsub = res;
    }
  }

  // Initial fetch
  update();

  return () => {
    if (unsubscribed) {
      return;
    }
    unsubscribed = true;
    if (unsub) {
      const fn = unsub;
      unsub = undefined;
      fn();
    }
  };
}

/**
 * Fetch the Household Device and Dashboard catalog for permission management.
 */
export async function fetchHouseholdCatalog(
  hass: HomeAssistant
): Promise<HouseholdCatalogResult> {
  if (!hass?.connection || typeof hass.callWS !== "function") {
    return {
      devices: [],
      household_devices: [],
      entities: [],
      dashboards: [],
    };
  }
  try {
    const res = (await hass.callWS({
      type: "domolux/catalog",
    })) as { catalog?: HouseholdCatalogResult } & HouseholdCatalogResult;
    return (
      res?.catalog ||
      (res?.devices || res?.dashboards
        ? (res as HouseholdCatalogResult)
        : null) || {
        devices: [],
        household_devices: [],
        entities: [],
        dashboards: [],
      }
    );
  } catch (_err) {
    return {
      devices: [],
      household_devices: [],
      entities: [],
      dashboards: [],
    };
  }
}
