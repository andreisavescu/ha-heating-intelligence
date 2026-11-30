"""Constants for Heating Intelligence."""
from homeassistant.const import Platform

DOMAIN = "heating_intelligence"
PLATFORMS = [Platform.SENSOR, Platform.BINARY_SENSOR, Platform.NUMBER]
CONF_ROOMS = "rooms"
CONF_CALIBRATION_HISTORY_DAYS = "calibration_history_days"
DEFAULT_CALIBRATION_HISTORY_DAYS = 90
CONF_NAME = "name"
CONF_FLOOR = "floor"
CONF_AREA = "area_m2"
CONF_ACH = "air_changes_per_hour"
CONF_UFH_SCREED_THICKNESS_CM = "ufh_screed_thickness_cm"
CONF_FLOOR_FINISH_ZONES = "floor_finish_zones"
CONF_DEMAND_ENTITY = "demand_entity"
CONF_TEMPERATURE_ENTITY = "temperature_entity"
CONF_WINDOW_ENTITY = "window_entity"
CONF_HUMIDITY_ENTITY = "humidity_entity"
CONF_CO2_ENTITY = "co2_entity"
CONF_ENABLE_CO2 = "enable_co2"
CONF_WATER_TEMPERATURE_ENTITY = "water_temperature_entity"
CONF_RETURN_WATER_TEMPERATURE_ENTITY = "return_water_temperature_entity"
CONF_WATER_FLOW_RATE_ENTITY = "water_flow_rate_entity"
CONF_GROUND_FLOOR_THERMAL_OUTPUT_ENTITY = "ground_floor_thermal_output_entity"
CONF_UPSTAIRS_THERMAL_OUTPUT_ENTITY = "upstairs_thermal_output_entity"
CONF_PUMPS = "pumps"
CONF_PUMP_POWER_ENTITY = "power_entity"
CONF_PUMP_ENERGY_ENTITY = "energy_entity"
CARD_URL = "/heating_intelligence"
CARD_FILENAME = "heating-intelligence-card.js"
CONF_OUTDOOR_TEMPERATURE_ENTITY = "outdoor_temperature_entity"
CONF_SOLAR_RADIATION_ENTITY = "solar_radiation_entity"
CONF_WEATHER_ENTITY = "weather_entity"
CONF_WIND_SPEED_ENTITY = "wind_speed_entity"
CONF_WIND_DIRECTION_ENTITY = "wind_direction_entity"
CONF_WIND_GUST_ENTITY = "wind_gust_entity"
CONF_OUTDOOR_HUMIDITY_ENTITY = "outdoor_humidity_entity"
CONF_DEW_POINT_ENTITY = "dew_point_entity"
CONF_OUTDOOR_PRESSURE_ENTITY = "outdoor_pressure_entity"
CONF_ATTIC_TEMPERATURE_ENTITY = "attic_temperature_entity"
CONF_GROUND_TEMPERATURE_ENTITY = "ground_temperature_entity"
CONF_ATTIC_HUMIDITY_ENTITY = "attic_humidity_entity"
CONF_DELTA_T_ENTITY = "delta_t_entity"
CONF_GAS_CONSUMPTION_ENTITY = "gas_consumption_entity"
CONF_HEATING_GAS_ENTITY = "heating_gas_entity"
CONF_DHW_GAS_ENTITY = "dhw_gas_entity"
CONF_ELECTRICITY_CONSUMPTION_ENTITY = "electricity_consumption_entity"
CONF_GAS_ENERGY_FACTOR = "gas_energy_factor"
CONF_BOILER_EFFICIENCY = "boiler_efficiency"
CONF_ENVELOPE_AREA = "envelope_area_m2"
CONF_AC_POWER_ENTITY = "ac_power_entity"
CONF_AC_ENERGY_ENTITY = "ac_energy_entity"
CONF_AC_HEATING_COP = "ac_heating_cop"

CONF_ELECTRICITY_GROUND_FLOOR_ENTITY = "electricity_ground_floor_entity"
CONF_ELECTRICITY_UPSTAIRS_ENTITY = "electricity_upstairs_entity"
CONF_ELECTRICITY_BOILER_ENTITY = "electricity_boiler_entity"  # Legacy energy-meter option
CONF_ELECTRICITY_BOILER_POWER_ENTITY = "electricity_boiler_power_entity"
CONF_ELECTRICITY_BOILER_ENERGY_ENTITY = "electricity_boiler_energy_entity"

CONF_COMFORT_TARGET_C = "comfort_target_c"

# Optional editable building and heating-system assessment.
CONF_HOUSE_ASSESSMENT = "house_assessment"
CONF_WINDOWS = "windows"

CONF_BOILER_BURNER_ENTITY = "boiler_burner_entity"
CONF_BOILER_MODULATION_ENTITY = "boiler_modulation_entity"

# Shared evidence gates for normalized multi-zone identification and its absolute stage.
MULTIZONE_MINIMUM_TRAIN_INTERVALS = 24
MULTIZONE_MINIMUM_HOLDOUT_INTERVALS = 8
