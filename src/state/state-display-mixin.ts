import type { PropertyValues } from "lit";
import { computeFormatFunctions } from "../common/translations/entity-state";
import type { Constructor, HomeAssistant } from "../types";
import type { HassBaseEl } from "./hass-base-mixin";

export default <T extends Constructor<HassBaseEl>>(superClass: T) => {
  class StateDisplayMixin extends superClass {
    private _formatFunctionsVersion = 0;

    protected hassConnected() {
      super.hassConnected();
      this._updateFormatFunctions();
    }

    protected willUpdate(changedProps: PropertyValues<this>) {
      super.willUpdate(changedProps);

      if (!changedProps.has("hass")) {
        return;
      }
      const oldHass = changedProps.get("hass") as HomeAssistant | undefined;

      if (
        this.hass &&
        (!oldHass ||
          this.hass.localize !== oldHass.localize ||
          this.hass.locale !== oldHass.locale ||
          this.hass.config !== oldHass.config ||
          this.hass.entities !== oldHass.entities ||
          this.hass.devices !== oldHass.devices ||
          this.hass.areas !== oldHass.areas ||
          this.hass.floors !== oldHass.floors)
      ) {
        this._updateFormatFunctions();
      }
    }

    private _updateFormatFunctions = async () => {
      if (!this.hass?.config) {
        return;
      }

      const version = ++this._formatFunctionsVersion;
      const { localize, locale, config, entities, devices, areas, floors } =
        this.hass;
      const formatFunctions = await computeFormatFunctions(
        localize,
        locale,
        config,
        entities,
        devices,
        areas,
        floors
      );

      // Ignore stale results when a newer update was requested while this
      // async computation was in flight.
      if (version !== this._formatFunctionsVersion || !this.hass) {
        return;
      }

      this._updateHass(formatFunctions);
    };
  }
  return StateDisplayMixin;
};
