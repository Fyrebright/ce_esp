import os

import edge_sim_py as esp
from carbon_intensity import HistoricalFetcher
from resource_algo import CarbonEdgeRedeployer

esp.NetworkLink.__hash__ = object.__hash__

import matplotlib.pyplot as plt
import pandas as pd
from matplotlib import dates as mdates

from generate_geo_dataset import static_users

# from edge_sim_py.dataset_generator.placement import worst_fit_registries
from resource_algo import CarbonEdgeRedeployer


# convert time step to timestamps of days in 2023
def time_step_to_timestamp(time_step):
    start_date = pd.Timestamp("2023-01-01")
    return start_date + pd.to_timedelta(time_step, unit="D")

def _plot_settings(fig,axs):
    for ax in axs:
        # ax.xaxis.set_major_locator(mdates.MonthLocator(bymonth=(3, 6, 9)))
        # ax.xaxis.set_minor_locator(mdates.MonthLocator())

        ax.xaxis.set_major_locator(mdates.MonthLocator())
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%b"))
        ax.tick_params(axis="x", labelrotation=0)
    fig.tight_layout()

def plot_energy(energy_log_path):
    # Load the energy log CSV file into a pandas DataFrame
    energy_cols = [
        "time_step",
        "server_id",
        "active",
        "power_w",
        "energy_kwh",
        "carbon_intensity_g_per_kwh",
        "carbon_emissions_g",
        "server_coordinate",
        "server_zone_key",
    ]
    energy_log_df = pd.read_csv(energy_log_path, names=energy_cols, header=0)
    energy_log_df["timestamp"] = energy_log_df["time_step"].apply(time_step_to_timestamp)

    # Aggregate emissions across servers for each timestamp
    daily_emissions = energy_log_df.groupby("timestamp", as_index=False)["carbon_emissions_g"].sum()

    weekly_energy_df = energy_log_df.groupby([pd.Grouper(key="timestamp", freq="W")], as_index=False).sum()

    # plot the energy consumption over time
    fig, axs = plt.subplots(3, 1, figsize=(7, 10), sharex=True)

    # remove gutters
    plt.subplots_adjust(hspace=0.0)

    axs[0].plot(weekly_energy_df["timestamp"], weekly_energy_df["carbon_emissions_g"])

    # Smooth the carbon emissions data using a rolling window of 10 time steps
    daily_emissions["carbon_emissions_g_smooth"] = daily_emissions["carbon_emissions_g"].rolling(window=10, min_periods=1).mean()
    axs[0].set_ylabel("Carbon\nEmissions (g)")

    # Cumulative carbon emissions over time
    axs[1].plot(daily_emissions["timestamp"], daily_emissions["carbon_emissions_g"].cumsum())
    axs[1].set_ylabel("Cumulative\nCarbon\nEmissions (g)")

    # Break down of carbon emissions by server
    server_emissions = (
        energy_log_df.groupby(["server_zone_key", pd.Grouper(key="timestamp", freq="W")]).sum()
        # .pivot(index="timestamp", columns="server_zone_key", values="carbon_emissions_g")
    )
    # print(server_emissions)
    zone_keys = server_emissions.index.get_level_values("server_zone_key").unique()
    for i, zone_key in enumerate(zone_keys):
        zone_emissions = server_emissions.xs(zone_key, level="server_zone_key")
        axs[2].plot(
            zone_emissions.index,
            zone_emissions["carbon_emissions_g"],
            label=f"Server {zone_key}",
        )

    axs[2].set_ylabel("Carbon\nEmissions\nby Server (g)")
    axs[2].legend(title="Server Zone Key", bbox_to_anchor=(1.05, 1), loc="upper left")

    axs[-1].set_xlabel("Time")
    _plot_settings(fig,axs)
    
    fig.suptitle("Carbon Emissions Over Time")
    # plt.show()

    print("total carbon emissions: ", daily_emissions["carbon_emissions_g"].sum())


def plot_placements(energy_log_path, placement_log_path):
    energy_cols = [
        "time_step",
        "server_id",
        "active",
        "power_w",
        "energy_kwh",
        "carbon_intensity_g_per_kwh",
        "carbon_emissions_g",
        "server_coordinate",
        "server_zone_key",
    ]
    energy_log_df = pd.read_csv(energy_log_path, names=energy_cols, header=0)
    energy_log_df["timestamp"] = energy_log_df["time_step"].apply(time_step_to_timestamp)

    # Load the placement log CSV file into a pandas DataFrame
    placement_cols = [
        "time_step",
        "app_id",
        "server_id",
        "server_active",
        "server_carbon_intensity_g_per_kwh",
        "server_coordinate",
        "server_zone_key",
    ]
    placement_log_df = pd.read_csv(placement_log_path, names=placement_cols, header=0)
    placement_log_df["timestamp"] = placement_log_df["time_step"].apply(time_step_to_timestamp)
    placement_log_df["server_carbon_intensity_g_per_kwh"] = pd.to_numeric(placement_log_df["server_carbon_intensity_g_per_kwh"])

    # convert server_zone_key to columns
    df_weekly = (
        placement_log_df.groupby(["server_zone_key", pd.Grouper(key="timestamp", freq="ME")])[("app_id")]
        .count()
        .unstack(level="server_zone_key")
        .fillna(0)
    )
    df_weekly_ci = (
        energy_log_df.groupby(["server_zone_key", pd.Grouper(key="timestamp", freq="ME")])[("carbon_intensity_g_per_kwh")]
        .mean()
        .unstack(level="server_zone_key")
    )

    # Plot number of services placed on each server over time
    fig, axs = plt.subplots(2, 1, figsize=(10, 7),constrained_layout=True)
    cmap = plt.get_cmap("tab10")

    # Number of services placed on each server/zone
    zone_keys = df_weekly.columns.intersection(df_weekly_ci.columns)
    for i, zone_key in enumerate(zone_keys):
        if zone_key not in df_weekly.columns:
            continue
        axs[0].plot(df_weekly.index, df_weekly[zone_key].values, label=f"Server {zone_key}")
    axs[0].set_ylabel("Number of Services Placed")
    axs[0].legend(bbox_to_anchor=(1.05, 1), loc="upper left")

    # Carbon intensity of each server/zone
    for i, zone_key in enumerate(zone_keys):
        if zone_key not in df_weekly_ci.columns:
            continue
        axs[1].plot(df_weekly_ci.index, df_weekly_ci[zone_key].values, label=f"Server {zone_key}")
    axs[1].set_ylabel("Carbon Intensity (g/kWh)")
    axs[1].legend(bbox_to_anchor=(1.05, 1), loc="upper left")

    plt.xlabel("Time")
    axs[-1].set_xlabel("Time")

    _plot_settings(fig,axs)
    # plt.suptitle("Number of Services Placed on Each Server Over Time")
    # plt.show()

def plot_services_per_server(simulator):
    edge_server_log = pd.DataFrame(simulator.agent_metrics["EdgeServer"])
    edge_server_log["n_services"] = edge_server_log["Services"].apply(lambda x:len(x))
    edge_server_log["timestamp"] = edge_server_log["Time Step"].apply(time_step_to_timestamp)
    edge_server_log["Coordinates"] = edge_server_log["Coordinates"].apply(lambda x: tuple(x))

    server_df = pd.read_csv("data/wn_servers-2020-07-19.csv", index_col=0)

    locations_counts, loc_names = [], []
    for edge_server_loc in edge_server_log["Coordinates"].unique():
        edge_log = edge_server_log[edge_server_log["Coordinates"] == edge_server_loc]
        lat,lon = edge_log["Coordinates"].values[0]
        loc_name = server_df[(server_df["latitude"] == lat) & (server_df["longitude"] == lon)]["name"].values[0]
        locations_counts += [edge_log.groupby("timestamp").first()["n_services"]]
        loc_names += [loc_name]

    fig, axs = plt.subplots(1, 1, figsize=(10, 3), sharex=True)
    axs = [axs]
    axs[0].stackplot(edge_server_log["timestamp"].unique(), locations_counts, labels=loc_names, baseline='zero')

    fig.suptitle("Services per Server")
    axs[0].set_xlabel("Time Step")
    axs[0].set_ylabel("Number of Services")
    axs[0].legend(title="Server ID", bbox_to_anchor=(1.05, 1), loc="upper left")

    _plot_settings(fig, axs)
    # plt.show()

if __name__ == "__main__":
    stopping_criterion = lambda model: model.schedule.steps == 360

    log_dir = "logs/tmp"
    log_postfix = "dev"
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)
    energy_log_path = f"logs/ce_esp_energy{log_postfix}.csv"
    placement_log_path = f"logs/ce_esp_placement{log_postfix}.csv"

    rerun_sim = True
    if rerun_sim:
        carbon_edge_redeploy = CarbonEdgeRedeployer(
            energy_log_path=energy_log_path,
            placement_log_path=placement_log_path,
            cooldown_interval=1,
            tick_unit="minutes",
            tick_duration=60*24,
        )

        simulator = esp.Simulator(
            dump_interval=float("inf"),  # Disable msgpack disk/memory dumps
            tick_unit="seconds",
            tick_duration=1,
            stopping_criterion=stopping_criterion,
            resource_management_algorithm=carbon_edge_redeploy,
            resource_management_algorithm_parameters={"energy_log_path": energy_log_path, "placement_log_path": placement_log_path},
            user_defined_functions=[static_users],
        )

        # Loading our dataset
        simulator.initialize(input_file="datasets/geo_dataset_app_auto.json")

        simulator.run_model()

    plot_energy(energy_log_path)
    plot_placements(energy_log_path, placement_log_path)
    plot_services_per_server(simulator)
    plt.show()
