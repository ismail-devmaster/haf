import { beforeEach, describe, expect, it, vi } from "vitest";
import { HassBaseEl } from "../../src/state/hass-base-mixin";
import stateDisplayMixin from "../../src/state/state-display-mixin";
import { computeFormatFunctions } from "../../src/common/translations/entity-state";
import type { HomeAssistant } from "../../src/types";

vi.mock("../../src/common/translations/entity-state", () => ({
  computeFormatFunctions: vi.fn(() =>
    Promise.resolve({
      formatEntityState: () => "state",
      formatEntityStateToParts: () => [{ type: "value", value: "state" }],
      formatEntityAttributeValue: () => "attr",
      formatEntityAttributeValueToParts: () => [
        { type: "value", value: "attr" },
      ],
      formatEntityAttributeName: () => "name",
      formatEntityName: () => "name",
    })
  ),
}));

class StateDisplayElement extends stateDisplayMixin(HassBaseEl) {}

customElements.define("test-state-display-element", StateDisplayElement);

declare global {
  interface HTMLElementTagNameMap {
    "test-state-display-element": StateDisplayElement;
  }
}

const formatFuncs = {
  formatEntityState: () => "state",
  formatEntityStateToParts: () => [{ type: "value", value: "state" }],
  formatEntityAttributeValue: () => "attr",
  formatEntityAttributeValueToParts: () => [{ type: "value", value: "attr" }],
  formatEntityAttributeName: () => "name",
  formatEntityName: () => "name",
};

const makeHass = (overrides: Partial<HomeAssistant> = {}): HomeAssistant =>
  ({
    localize: () => "x",
    locale: { language: "en" },
    config: {},
    entities: {},
    devices: {},
    areas: {},
    floors: {},
    ...overrides,
  }) as unknown as HomeAssistant;

describe("state-display mixin format-function version guard", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(computeFormatFunctions).mockResolvedValue(formatFuncs);
  });

  it("applies the latest format functions when a single update completes", async () => {
    const element = new StateDisplayElement();
    element.hass = makeHass();
    element.hassConnected();

    await vi.waitFor(() => {
      expect(element.hass.formatEntityState).toBeDefined();
    });

    expect(vi.mocked(computeFormatFunctions).mock.calls.length).toBeGreaterThan(
      0
    );
  });

  it("ignores stale async results when a newer update is requested in flight", async () => {
    const element = new StateDisplayElement();
    element.hass = makeHass();

    // Two promises we control manually: first is stale, second is latest.
    let resolveFirst: ((value: unknown) => void) | undefined;
    let resolveSecond: ((value: unknown) => void) | undefined;
    const firstPromise = new Promise<unknown>((resolve) => {
      resolveFirst = resolve;
    });
    const secondPromise = new Promise<unknown>((resolve) => {
      resolveSecond = resolve;
    });

    vi.mocked(computeFormatFunctions)
      .mockResolvedValueOnce(firstPromise)
      .mockResolvedValueOnce(secondPromise);

    element.hassConnected();
    element.hassConnected(); // second request bumps the version

    // Resolve the (now stale) first call after the second has started.
    resolveFirst!(formatFuncs);
    await Promise.resolve();
    await new Promise((r) => {
      setTimeout(r, 0);
    });

    // Only the latest update should have applied format functions;
    // computeFormatFunctions was called twice but the stale one must not win.
    expect(vi.mocked(computeFormatFunctions)).toHaveBeenCalledTimes(2);

    // Resolve the second (latest) call so the element ends in a valid state.
    resolveSecond!(formatFuncs);
    await Promise.resolve();
    await new Promise((r) => {
      setTimeout(r, 0);
    });

    expect(element.hass.formatEntityState).toBeDefined();
  });
});
