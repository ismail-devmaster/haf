import { describe, it, expect, vi, beforeEach } from "vitest";

import "../../../src/panels/domolux-dashboard/ha-domolux-dashboard";
import type { HaDomoluxDashboard } from "../../../src/panels/domolux-dashboard/ha-domolux-dashboard";
import type { HomeAssistant } from "../../../src/types";
import { clearViewCache } from "../../../src/data/domolux_view_client";

const wait = (ms: number) =>
  new Promise<void>((resolve) => {
    setTimeout(resolve, ms);
  });

function createMockHass(options: {
  userId?: string;
  allViewsAllowed?: boolean;
  defaultAccessLevel?: "none" | "read" | "control";
  viewRules?: Record<string, "allow" | "deny">;
  wsError?: any;
}): HomeAssistant {
  const {
    userId = "user-123",
    allViewsAllowed = false,
    defaultAccessLevel = "none",
    viewRules = {},
    wsError = null,
  } = options;

  let eventCallback: ((event: any) => void) | undefined;

  const mockCallWS = vi.fn().mockImplementation((msg: any) => {
    if (wsError) {
      return Promise.reject(wsError);
    }
    if (msg.type === "domolux/view/get") {
      return Promise.resolve({
        view: {
          view_id: "v-1",
          view_path: "other-view",
          title: "Other View",
          icon: "mdi:lightbulb",
          layout: "grid",
          cards: [
            {
              card_id: "c1",
              card_type: "entities",
              title: "Test",
              entities: [],
            },
          ],
          created_at: "2026-10-06T00:00:00Z",
          updated_at: "2026-10-06T00:00:00Z",
          created_by: "user-123",
        },
      });
    }
    if (msg.type === "domolux/view/get") {
      return Promise.resolve({
        view: {
          view_id: "v-1",
          view_path: "other-view",
          title: "Other View",
          icon: "mdi:lightbulb",
          layout: "grid",
          cards: [
            {
              card_id: "c1",
              card_type: "entities",
              title: "Test",
              entities: [],
            },
          ],
          created_at: "2026-10-06T00:00:00Z",
          updated_at: "2026-10-06T00:00:00Z",
          created_by: "user-123",
        },
      });
    }
    if (msg.type === "domolux/permission/my_views") {
      return Promise.resolve({
        user_id: userId,
        all_views_allowed: allViewsAllowed,
        default_access_level: defaultAccessLevel,
        view_rules: viewRules,
      });
    }
    return Promise.resolve({});
  });

  const subscribeEvents = vi
    .fn()
    .mockImplementation((cb: (event: any) => void, eventType: string) => {
      if (eventType === "domolux_permissions_updated") {
        eventCallback = cb;
      }
      return Promise.resolve(() => {
        eventCallback = undefined;
      });
    });

  return {
    user: {
      id: userId,
      username: "test_user",
      name: "Test User",
      is_admin: false,
      is_owner: false,
      is_disabled: false,
    },
    localize: (key: string) => key,
    connection: {
      subscribeEvents,
    } as any,
    callWS: mockCallWS,
    triggerPermissionEvent: (targetUserId?: string) => {
      if (eventCallback) {
        eventCallback({ data: { user_id: targetUserId || userId } });
      }
    },
  } as unknown as HomeAssistant & {
    triggerPermissionEvent: (targetUserId?: string) => void;
  };
}

describe("ha-domolux-dashboard component", () => {
  let element: HaDomoluxDashboard;

  beforeEach(() => {
    document.body.innerHTML = "";
    clearViewCache();
    element = document.createElement("ha-domolux-dashboard");
    element.innerHTML = "<p id='child-content'>Secret Dashboard Content</p>";
    document.body.appendChild(element);
  });

  it("renders slotted content when all_views_allowed is true (Father/Admin/Owner)", async () => {
    const hass = createMockHass({
      allViewsAllowed: true,
    });
    element.hass = hass;

    await element.updateComplete;
    // Wait for async permission subscription resolution
    await wait(10);
    await element.updateComplete;

    const shadowRoot = element.shadowRoot!;
    expect(shadowRoot.querySelector(".dashboard-content")).not.toBeNull();
    expect(shadowRoot.querySelector(".access-denied-card")).toBeNull();
  });

  it("renders Access Denied banner when all_views_allowed is false and default access is none", async () => {
    const hass = createMockHass({
      allViewsAllowed: false,
      defaultAccessLevel: "none",
      viewRules: {},
    });
    element.hass = hass;

    await element.updateComplete;
    await wait(10);
    await element.updateComplete;

    const shadowRoot = element.shadowRoot!;
    expect(shadowRoot.querySelector(".access-denied-card")).not.toBeNull();
    expect(shadowRoot.textContent).toContain("Access Denied / تم رفض الوصول");
    expect(shadowRoot.querySelector(".dashboard-content")).toBeNull();
  });

  it("allows access when explicit view rule is 'allow'", async () => {
    element.viewPath = "kitchen-view";
    const hass = createMockHass({
      allViewsAllowed: false,
      defaultAccessLevel: "none",
      viewRules: {
        "kitchen-view": "allow",
      },
    });
    element.hass = hass;

    await element.updateComplete;
    await wait(10);
    await element.updateComplete;

    const shadowRoot = element.shadowRoot!;
    expect(shadowRoot.querySelector(".dashboard-content")).not.toBeNull();
    expect(shadowRoot.querySelector(".access-denied-card")).toBeNull();
  });

  it("denies access when explicit view rule is 'deny' even if default access level is read", async () => {
    element.viewPath = "secret-view";
    const hass = createMockHass({
      allViewsAllowed: false,
      defaultAccessLevel: "read",
      viewRules: {
        "secret-view": "deny",
      },
    });
    element.hass = hass;

    await element.updateComplete;
    await wait(10);
    await element.updateComplete;

    const shadowRoot = element.shadowRoot!;
    expect(shadowRoot.querySelector(".access-denied-card")).not.toBeNull();
    expect(shadowRoot.querySelector(".dashboard-content")).toBeNull();
  });

  it("falls back to default_access_level when no explicit view rule exists", async () => {
    element.viewPath = "other-view";
    const hass = createMockHass({
      allViewsAllowed: false,
      defaultAccessLevel: "read",
      viewRules: {},
    });
    element.hass = hass;

    await element.updateComplete;
    await wait(10);
    await element.updateComplete;

    const shadowRoot = element.shadowRoot!;
    expect(shadowRoot.querySelector(".dashboard-content")).not.toBeNull();
    expect(shadowRoot.querySelector(".access-denied-card")).toBeNull();
  });

  it("instantly revokes access and unmounts dashboard DOM on real-time permission event", async () => {
    const currentResponse = {
      allViewsAllowed: false,
      defaultAccessLevel: "read" as const,
      viewRules: {} as Record<string, "allow" | "deny">,
    };

    const hass = createMockHass(currentResponse);
    element.hass = hass;

    await element.updateComplete;
    await wait(10);
    await element.updateComplete;

    // Initially allowed via default_access_level = "read"
    expect(
      element.shadowRoot!.querySelector(".dashboard-content")
    ).not.toBeNull();

    // Revoke access on server side
    (hass.callWS as any).mockImplementation((msg: any) => {
      if (msg.type === "domolux/view/get") {
        return Promise.resolve({
          view: {
            view_id: "v-1",
            view_path: "other-view",
            title: "Other View",
            icon: "mdi:lightbulb",
            layout: "grid",
            cards: [
              {
                card_id: "c1",
                card_type: "entities",
                title: "Test",
                entities: [],
              },
            ],
            created_at: "2026-10-06T00:00:00Z",
            updated_at: "2026-10-06T00:00:00Z",
            created_by: "user-123",
          },
        });
      }
      if (msg.type === "domolux/permission/my_views") {
        return Promise.resolve({
          user_id: "user-123",
          all_views_allowed: false,
          default_access_level: "none",
          view_rules: {},
        });
      }
      return Promise.resolve({});
    });

    // Trigger bus event
    (hass as any).triggerPermissionEvent("user-123");

    await wait(10);
    await element.updateComplete;

    // Verify DOM was instantly unmounted and replaced with access denied card
    const shadowRoot = element.shadowRoot!;
    expect(shadowRoot.querySelector(".dashboard-content")).toBeNull();
    expect(shadowRoot.querySelector(".access-denied-card")).not.toBeNull();
  });

  it("skips re-render on hass entity-state updates with same user and connection", async () => {
    const hass = createMockHass({ allViewsAllowed: true });
    element.hass = hass;
    await element.updateComplete;
    await wait(10);
    await element.updateComplete;

    const originalRender = (element as any).render.bind(element);
    const renderSpy = vi.fn(originalRender);
    (element as any).render = renderSpy;

    element.hass = {
      ...hass,
      states: { "light.kitchen": { state: "on" } },
    } as unknown as HomeAssistant;
    await element.updateComplete;
    await wait(0);

    expect(renderSpy).not.toHaveBeenCalled();
  });

  it("reuses cached view on permission refresh without a duplicate WS fetch", async () => {
    element.viewPath = "other-view";
    const hass = createMockHass({
      allViewsAllowed: false,
      defaultAccessLevel: "read",
      viewRules: {},
    });
    element.hass = hass;
    await element.updateComplete;
    await wait(10);
    await element.updateComplete;

    const getCalls = () =>
      (hass.callWS as any).mock.calls.filter(
        (call: any[]) => call[0].type === "domolux/view/get"
      ).length;
    expect(getCalls()).toBe(1);
    expect(element.shadowRoot!.textContent).toContain("Other View");

    (hass as any).triggerPermissionEvent("user-123");
    await wait(10);
    await element.updateComplete;

    expect(getCalls()).toBe(1);
    expect(element.shadowRoot!.textContent).toContain("Other View");
  });

  it("ignores stale view responses when the route path changes mid-load", async () => {
    const pending = new Map<string, (value: unknown) => void>();
    const hass = createMockHass({ allViewsAllowed: true });
    (hass.callWS as any).mockImplementation((msg: any) => {
      if (msg.type === "domolux/permission/my_views") {
        return Promise.resolve({
          user_id: "user-123",
          all_views_allowed: true,
          default_access_level: "none",
          view_rules: {},
        });
      }
      if (msg.type === "domolux/view/get") {
        return new Promise((resolve) => {
          pending.set(msg.view_path, resolve);
        });
      }
      return Promise.resolve({});
    });

    element.viewPath = "first-view";
    element.hass = hass;
    await vi.waitFor(() => expect(pending.has("first-view")).toBe(true));

    element.viewPath = "second-view";
    await vi.waitFor(() => expect(pending.has("second-view")).toBe(true));

    const makeView = (viewId: string, path: string, title: string) => ({
      view: {
        view_id: viewId,
        view_path: path,
        title,
        icon: "mdi:home",
        layout: "grid",
        cards: [],
        created_at: "2026-10-06T00:00:00Z",
        updated_at: "2026-10-06T00:00:00Z",
        created_by: "user-123",
      },
    });

    pending.get("second-view")!(makeView("v-2", "second-view", "Second View"));
    await wait(0);
    await element.updateComplete;
    expect(element.shadowRoot!.textContent).toContain("Second View");

    pending.get("first-view")!(makeView("v-1", "first-view", "First View"));
    await wait(0);
    await element.updateComplete;
    expect(element.shadowRoot!.textContent).toContain("Second View");
    expect(element.shadowRoot!.textContent).not.toContain("First View");
  });

  it("releases the view update subscription when disconnected", async () => {
    element.viewPath = "other-view";
    const hass = createMockHass({
      allViewsAllowed: false,
      defaultAccessLevel: "read",
      viewRules: {},
    });
    element.hass = hass;
    await element.updateComplete;
    await wait(10);
    await element.updateComplete;
    expect(typeof (element as any)._unsubView).toBe("function");

    element.remove();
    expect((element as any)._unsubView).toBeUndefined();
  });
});
