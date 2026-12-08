import itertools
import json
import os
import random
random.seed(1)

import pandas as pd

from edge_sim_py import ComponentManager, provision_container_registry
from edge_sim_py.components import (
    Application,
    BaseStation,
    ContainerImage,
    EdgeServer,
    NetworkLink,
    NetworkSwitch,
    Service,
    Topology,
    User,
)
from edge_sim_py.components.container_layer import ContainerLayer
from edge_sim_py.components.power_models import LinearServerPowerModel
from edge_sim_py.components.user_access_patterns.random_duration_and_interval_access_pattern import (
    RandomDurationAndIntervalAccessPattern,
)
from edge_sim_py.dataset_generator import (
    create_container_registries,
    e5430,
    e5507,
    e5645,
    jetson_nano,
    jetson_tx2,
    raspberry_pi4,
    sample_switch,
)
from edge_sim_py.dataset_generator.placement import random_fit_registries, random_fit_services, worst_fit_registries


GHZ = 10**9

# Configure simulations
BANDWIDTH_DEFAULT = 1000
LATENCY_LIMIT = 20

N_USERS = 30
APPS_PER_USER = 1

N_SERVERS_PER_LOCATION = 2
# EDGE_SERVER_LOCATIONS = ["Oslo", "Paris", "Vienna", "Zagreb"]

EDGE_SERVER_LOCATIONS = ["Miami", "Jacksonville", "Atlanta", "Knoxville", "Denver"]
SERVER_MODELS = [
    e5430,
    e5507,
    e5645,
    jetson_nano,
    jetson_tx2,
    raspberry_pi4,
]

APP_SPECS = [
    # {
    #     "label_of_app": "crowd counting",
    #     "number_of_objects": 44,
    #     "number_of_services": 5,
    #     "name_of_services": ["alpine", "python", "nginx", "redis", "mobilenetssd"],
    # },
    # {
    #     "label_of_app": "face recognition",
    #     "number_of_objects": 6,
    #     "number_of_services": 5,
    #     "name_of_services": ["ubuntu", "python", "envoy", "aerospike", "yolov8"],
    # },
    # {
    #     "label_of_app": "crowd counting ml dev",
    #     "number_of_objects": 1,
    #     "number_of_services": 6,
    #     "name_of_services": [
    #         "ubuntu",
    #         "python",
    #         "envoy",
    #         "kafka",
    #         "pytorch",
    #         "mobilenetssd",
    #     ],
    # },
    # {
    #     "label_of_app": "face recognition ml dev",
    #     "number_of_objects": 1,
    #     "number_of_services": 6,
    #     "name_of_services": [
    #         "ubuntu",
    #         "python",
    #         "envoy",
    #         "kafka",
    #         "tensorflow",
    #         "yolov8",
    #     ],
    # },
    {
        "label_of_app": "yolov8",
        "number_of_objects": 1,
        "number_of_services": 1,
        "name_of_services": [
            "yolov8",
        ],
    },
    {
        "label_of_app": "mobilenetssd",
        "number_of_objects": 1,
        "number_of_services": 1,
        "name_of_services": [
            "mobilenetssd",
        ],
    },
]

SERVICE_SPECS = {
    "ubuntu": {"cpu_demand": 1, "memory_demand": 350, "cpu_cycles_demand": (25_000 * 350), "state": 0},
    "alpine": {"cpu_demand": 1, "memory_demand": 60, "cpu_cycles_demand": (55_00 * 60), "state": 0},
    "nginx": {"cpu_demand": 1, "memory_demand": 60, "cpu_cycles_demand": (35_00 * 60), "state": 0},
    "redis": {"cpu_demand": 1, "memory_demand": 60, "cpu_cycles_demand": (15_000 * 60), "state": 0},
    "kafka": {"cpu_demand": 1, "memory_demand": 350, "cpu_cycles_demand": (25_000 * 350), "state": 0},
    "aerospike": {"cpu_demand": 1, "memory_demand": 250, "cpu_cycles_demand": (20_000 * 250), "state": 0},
    "envoy": {"cpu_demand": 1, "memory_demand": 150, "cpu_cycles_demand": (25_000 * 150), "state": 0},
    "python": {"cpu_demand": 1, "memory_demand": 60, "cpu_cycles_demand": (30_000 * 60), "state": 0},
    "pytorch": {"cpu_demand": 1, "memory_demand": 1024, "cpu_cycles_demand": (3_000_000 * 1024), "state": 0},
    "tensorflow": { "cpu_demand": 1,"memory_demand": 1024, "cpu_cycles_demand": (3_000_000 * 1024), "state": 0},
    "yolov8": {"cpu_demand": 1, "memory_demand": 800, "cpu_cycles_demand": (250_000 * 800), "state": 0},
    "mobilenetssd": {"cpu_demand": 1, "memory_demand": 450, "cpu_cycles_demand": (90_000 * 450), "state": 0},
}



def static_users(user):
    # Keep only the current coordinate instead of extending by 10 every tick
    if not user.coordinates_trace:
        user.coordinates_trace.append(user.coordinates)

def custom_edge():
    edge_server = EdgeServer()
    edge_server.model_name = "CustomEdge"

    # Capacity
    edge_server.cpu = 10
    edge_server.memory = 4096
    edge_server.disk = 102400
    edge_server.cpu_cycle = 2.66 * GHZ

    # Power-related attributes
    edge_server.power_model_parameters = {
        "max_power_consumption": 110,
        "static_power_percentage": 0.1,
    }

    # Specifying the edge server's power model
    edge_server.power_model = LinearServerPowerModel

    return edge_server


def create_apps_services(users):
    applications, services = [], []

    current_dir_dataset = os.path.dirname(__file__)
    read_file = os.path.join(current_dir_dataset, "container_images.json")

    with open("container_images.json", "r", encoding="UTF-8") as read_file:
        container_image_specifications = json.load(read_file)

    ### Manually add "registry" image specification from DockerHub in container_images.json to be used by container registries
    container_registry_image = {
        "name": "registry",
        "digest": "sha256:12120425f07de11a1b899e418d4b0ea174c8d4d572d45bdb640f93bc7ca06a3d",
        "layers": [
            {
                "digest": "sha256:ce7f800efff9a5cfddf4805e3887943b4a7bd97cf83140587336261130ece03b",
                # "size": 17.5,
                "size": 0,
            },
            {
                "digest": "sha256:30609d4f10ddcd7a9a6287abb4100a991745eb7c9db7cdeb1140ac547634a204",
                # "size": 7.35,
                "size": 0,
            },
        ],
    }
    container_image_specifications.append(container_registry_image)

    # Defining service image specifications
    service_image_specifications = [
        ###########################
        #### Operating Systems ####
        ###########################
        {"state": 0, "image_name": "ubuntu"},
        {"state": 0, "image_name": "alpine"},
        ###########################
        #### Language Runtimes ####
        ###########################
        {"state": 0, "image_name": "python"},
        ##############################
        #### Generic Applications ####
        ##############################
        {"state": 0, "image_name": "nginx"},  # Web server
        {"state": 0, "image_name": "envoy"},  # Web server
        ###########################
        #### Databases/Cache ####
        ###########################
        {
            "state": 0,
            "image_name": "redis",
        },  # Crowd Counting - highly optimized for low-latency access and high-throughput operations.
        {
            "state": 0,
            "image_name": "aerospike",
        },  # Face Recognition - high-throughput & low-latency streaming data where can manage large-scale streaming data
        {
            "state": 0,
            "image_name": "kafka",
        },  # ML Model Training & Developing - handle large volumes of data with low-latency access, retraining models with new data / deploying models needs real-time-access to large datasets
        ##############################
        #### Machine Learning Framework ####
        ##############################
        {"state": 0, "image_name": "pytorch"},  # Deep learning framework
        {"state": 0, "image_name": "tensorflow"},  # Deep learning framework
        ##############################
        #### Machine Learning Models ####
        ##############################
        {"state": 0, "image_name": "yolov8"},  # Object detection model
        {"state": 0, "image_name": "mobilenetssd"},  # Lightweight object detection model
    ]

    # Adding a "latest" tag to all container images
    condensed_images_metadata = []
    for container_image in container_image_specifications:
        container_image["tag"] = "latest"
        condensed_images_metadata.append(
            {
                "name": container_image["name"],
                "tag": container_image["tag"],
                "layers": container_image["layers"],
            }
        )

    container_registry_specifications = [
        {
            "number_of_objects": 1,
            # "cpu_demand": 1,
            # "memory_demand": 25.4,

            "cpu_demand": 0,
            "memory_demand": 0,
            "images": condensed_images_metadata,
        }
    ]

    # Parsing the specifications for container images and container registries
    container_registries = create_container_registries(
        container_registry_specifications=container_registry_specifications,
        container_image_specifications=container_image_specifications,
    )

    # Defining the initial placement for container images and container registries
    # worst_fit_registries(container_registry_specifications=container_registries, servers=EdgeServer.all())
    for server in EdgeServer.all():
        for registry in container_registries:
            provision_container_registry(registry, server)

    for user in users:
        # choose random app(s)
        app_sel = random.choices(APP_SPECS, k=APPS_PER_USER)
        for app_spec in app_sel:
            # Creating the application object
            app = Application(label=f"u{user.id}_app")

            # Assigning user to app
            user.communication_paths[str(app.id)] = None
            user.delays[str(app.id)] = None
            # user.delay_slas[str(app.id)] = LATENCY_LIMIT

            # Defining user's access pattern
            RandomDurationAndIntervalAccessPattern(
                user=user,
                app=app,
                start=random.choice([1, 3, 5, 8]),
                duration_values=[1, 2],
                interval_values=[1, 3, 5, 8],
            )

            # Defining the relationship attributes between the user and the application
            user._connect_to_application(app, LATENCY_LIMIT)

            # Creating the services that compose the application
            for service_name in app_spec["name_of_services"]:
                image_digest = next(
                    (img["digest"] for img in container_image_specifications if img["name"] == service_name), None
                )
                service = Service(
                    image_digest=image_digest,
                    # cpu_demand=service_demand_values[service_name]["cpu_demand"],
                    # memory_demand=service_demand_values[service_name]["memory_demand"],
                    # cpu_cycles_demand=service_demand_values[service_name]["cpu_cycles_demand"], # ARL-RT-TS-EC extension
                    # state=service_demand_values[service_name]["state"],
                    label=f"{service_name}_u{user.id}",
                    **SERVICE_SPECS[service_name],
                )

                # Connecting the application to its new service
                app.connect_to_service(service)
                app.label += f"_{service.label}"

                services.append(service)
            applications.append(app)

    return applications, services


def create_base_station(coordinates):
    base_station = BaseStation()
    base_station.wireless_delay = 0
    base_station.coordinates = coordinates

    # Creating network switch object using the "sample_switch()" generator
    network_switch = sample_switch()
    base_station._connect_to_network_switch(network_switch=network_switch)

    return base_station


def visualize_topology(users, base_stations, edge_servers, network_links, ax=None, crop=True, labels=None):
    import cartopy.crs as ccrs

    import cartopy.feature as cfeature
    import matplotlib.pyplot as plt

    proj = ccrs.Robinson()
    tf = ccrs.PlateCarree()
    fig = plt.figure(figsize=(12, 6))
    ax = fig.add_subplot(1, 1, 1, projection=proj)
    ax.set_global()
    ax.add_feature(cfeature.LAND, zorder=0, edgecolor="black")
    ax.add_feature(cfeature.OCEAN)
    ax.add_feature(cfeature.COASTLINE, zorder=1)
    ax.add_feature(cfeature.BORDERS, linestyle=":")
    ax.gridlines()

    # Plot network links
    links = [(nn.nodes[0].coordinates, nn.nodes[1].coordinates) for nn in network_links]
    for link in links:
        ax.plot([link[0][1], link[1][1]], [link[0][0], link[1][0]], color="orange", linewidth=0.5, transform=tf, zorder=0)

    # Plot base stations
    bs_xy = [(bs.coordinates[1], bs.coordinates[0]) for bs in base_stations.values()]
    # ax.scatter(*zip(*bs_xy), marker='^', color='blue', s=100, transform=tf, label='Base Stations')

    # Plot edge servers
    es_xy = [(es.coordinates[1], es.coordinates[0]) for es in edge_servers]
    ax.scatter(*zip(*es_xy), marker="s", color="red", s=50, transform=tf, label="Edge Servers")
    
    if labels:
        for (lat,lon),name in labels:
            ax.annotate(
                name,
                xy=(lon, lat),
                transform=tf,
                xytext=(0, 15),
                textcoords="offset pixels",
                verticalalignment="center",
                horizontalalignment="center",
                bbox=dict(facecolor="w", alpha=0.75, pad=0.1, edgecolor="r"),
            )

    # Plot users
    user_xy = [(user.coordinates[1], user.coordinates[0]) for user in users]
    ax.scatter(*zip(*user_xy), marker="o", color="green", s=10, alpha=1, transform=tf, label="Users")


    if crop:
        PADDING = 5.0
        ll_lat = min([bs.coordinates[0] for bs in base_stations.values()])
        ll_lon = min([bs.coordinates[1] for bs in base_stations.values()])
        ur_lat = max([bs.coordinates[0] for bs in base_stations.values()])
        ur_lon = max([bs.coordinates[1] for bs in base_stations.values()])
        ax.set_extent([ll_lon - PADDING, ur_lon + PADDING, ll_lat - PADDING, ur_lat + PADDING], crs=tf)


    ax.legend()
        
    plt.show()


def create_latency_table(max_latency=LATENCY_LIMIT):
    ping_df = pd.read_csv("data/wn_pings-2020-07-19-2020-07-20.csv")
    server_df = pd.read_csv("data/wn_servers-2020-07-19.csv", index_col=0)
    server_ids = [int(server_df[server_df["name"] == name].index.values[0]) for name in EDGE_SERVER_LOCATIONS]
    for name, id in zip(EDGE_SERVER_LOCATIONS, server_ids):
        ping_to = (
            pd.merge(ping_df[(ping_df["destination"] == id)], server_df, left_on="source", right_index=True)
            .set_index("source")
            .groupby(["source"])[["avg"]]
            .mean()
        )
        ping_from = (
            pd.merge(ping_df[(ping_df["source"] == id)], server_df, left_on="destination", right_index=True)
            .set_index("destination")
            .groupby(["destination"])[["avg"]]
            .mean()
        )
        pings_bidir = ping_from.join(ping_to, suffixes=("from", "to"))

        server_df[f"{name}_latency"] = (pings_bidir["avgfrom"] + pings_bidir["avgto"]) * 0.5

    server_df_merged = server_df[
        ["name", "continent", "latitude", "longitude"] + [f"{name}_latency" for name in EDGE_SERVER_LOCATIONS]
    ]

    # filter out servers with high latency
    server_df_merged["min_latency"] = server_df_merged[[f"{name}_latency" for name in EDGE_SERVER_LOCATIONS]].min(axis=1)
    server_df_merged = server_df_merged[server_df_merged["min_latency"] < max_latency]

    return server_df_merged


def add_network_topology(latency_df, server_coordinates):
    network_nodes = NetworkSwitch.all()
    topology = Topology()
    network_links = []

    topology.add_nodes_from(network_nodes)

    for u, v in itertools.combinations(network_nodes, r=2):
        if len(u.edge_servers) > 0:
            target_server_name = EDGE_SERVER_LOCATIONS[server_coordinates.index(u.coordinates)]
        elif len(v.edge_servers) > 0:
            target_server_name = EDGE_SERVER_LOCATIONS[server_coordinates.index(v.coordinates)]
            u, v = v, u
        else:
            # skip connections between non-server locations
            continue

        # New network link
        link = NetworkLink()
        link.topology = topology

        # List of network nodes connected by the link
        link.nodes = [u, v]

        # Replacing NetworkX's default link dictionary with the NetworkLink object
        topology.add_edge(u, v)
        topology._adj[u][v] = link
        topology._adj[v][u] = link

        # Latency from corresponding base stations
        ulat, ulon = u.coordinates
        vlat, vlon = v.coordinates
        v_name = latency_df[(latency_df["latitude"] == vlat) & (latency_df["longitude"] == vlon)]["name"].values[0]
        link["delay"] = (
            latency_df[(latency_df["latitude"] == vlat) & (latency_df["longitude"] == vlon)][
                f"{target_server_name}_latency"
            ].values[0]
            * 0.5
        )
        link["bandwith"] = BANDWIDTH_DEFAULT

        network_links.append(link)
        # print(f"{target_server_name}->{v_name}: " + str(link["delay"]) + "ms")

    return network_nodes, network_links, topology


def create_users(latency_df, n_users=N_USERS):
    """Randomly distribute users across locations"""
    users, user_locations = [], []
    unique_locations = set()
    for i in range(n_users):
        user = User()
        user.mobility_model = fast_static_users

        # Randomly select a location
        loc_row = latency_df.sample(n=1).iloc[0]
        unique_locations.add((loc_row["latitude"], loc_row["longitude"]))

        # cannot use _set_initial_position without existing base station, so add init
        # loc and trace
        user.coordinates = (loc_row["latitude"], loc_row["longitude"])
        user.coordinates_trace = [user.coordinates]

        users.append(user)
        user_locations.append((loc_row["latitude"], loc_row["longitude"]))
    return users, user_locations, unique_locations


if __name__ == "__main__":
    # Create latency table
    latency_df = create_latency_table(max_latency=LATENCY_LIMIT)

    server_coordinates = []
    for name in EDGE_SERVER_LOCATIONS:
        row = latency_df[latency_df["name"] == name]
        server_coordinates.append((row["latitude"].values[0], row["longitude"].values[0]))

    # create edge servers and their base stations
    tot_cap = dict(cpu=0, memory=0, disk=0, cpu_cycle=0)
    edge_servers = []
    base_stations = {}

    for i, server_name in enumerate(EDGE_SERVER_LOCATIONS):
        base_station = create_base_station(server_coordinates[i])
        base_stations[server_coordinates[i]] = base_station

        loc_cap = dict(cpu=0, memory=0, disk=0, cpu_cycle=0)
        for j in range(N_SERVERS_PER_LOCATION):

            edge_server = random.choice([custom_edge])()  #  + custom_edge?
            # edge_server = random.choice(SERVER_MODELS)() #  + custom_edge?
            if edge_server.power_model is None:
                edge_server.power_model = LinearServerPowerModel

            base_station._connect_to_edge_server(edge_server=edge_server)

            edge_server.additional_text = f"{server_name}_{j}"
            edge_servers.append(edge_server)

            loc_cap["cpu"] += edge_server.cpu
            loc_cap["memory"] += edge_server.memory
            loc_cap["disk"] += edge_server.disk
            loc_cap["cpu_cycle"] += edge_server.cpu_cycle

        print(
            f"{server_name:>10}: {N_SERVERS_PER_LOCATION} servers | "
            f"cpu:{loc_cap['cpu']:10d} | mem:{loc_cap['memory']:10d} | "
            f"disk:{loc_cap['disk']:10d} | cpu_cycle: {loc_cap['cpu_cycle']:10.4e}"
        )

        tot_cap["cpu"] += loc_cap["cpu"]
        tot_cap["memory"] += loc_cap["memory"]
        tot_cap["disk"] += loc_cap["disk"]
        tot_cap["cpu_cycle"] += loc_cap["cpu_cycle"]
    print(
        f"{''.join(['-']*100)}\n"
        f"{'total':>10}: {'':10} | "
        f"cpu:{tot_cap['cpu']:10d} | mem:{tot_cap['memory']:10d} | "
        f"disk:{tot_cap['disk']:10d} | cpu_cycle: {tot_cap['cpu_cycle']:10.4e}"
    )

    # Create users
    users, user_locations, unique_locations = create_users(latency_df, n_users=N_USERS)

    unique_locations |= set(server_coordinates)
    # Create base stations at unique locations
    for coordinates in unique_locations:
        if coordinates in server_coordinates:
            continue

        # Creating the base station object
        base_station = create_base_station(coordinates)
        base_stations[coordinates] = base_station

    # connect users to base stations
    for user in users:
        user.base_station = base_stations[user.coordinates]

    network_nodes, network_links, topology = add_network_topology(latency_df, server_coordinates)

    # visualize the topology
    visualize_topology(users, base_stations, edge_servers, network_links, labels=zip(server_coordinates,EDGE_SERVER_LOCATIONS))

    applications, services = create_apps_services(users)

    # Print total demand of all services/applications
    tot_demand = dict(cpu=0, memory=0, disk=0, cpu_cycle=0)
    for service in services:
        tot_demand["cpu"] += service.cpu_demand
        tot_demand["memory"] += service.memory_demand

        service_image = ContainerImage.find_by(attribute_name="digest", attribute_value=service.image_digest)
        for layer_digest in service_image.layers_digests:
            layer = ContainerLayer.find_by(attribute_name="digest", attribute_value=layer_digest)
            tot_demand["disk"] += layer.size

        tot_demand["cpu_cycle"] += service.cpu_cycles_demand
    print(
        f"{''.join(['-']*100)}\n"
        f"{'total demand':>10}: {'':8} | "
        f"cpu:{tot_demand['cpu']:10d} | mem:{tot_demand['memory']:10d} | "
        f"disk:{tot_demand['disk']:10d} | cpu_cycle: {tot_demand['cpu_cycle']:10.4e}"
    )

    print(
        f"{''.join(['-']*100)}\n"
        f"{'unique_locations':>16}: {len(unique_locations):6d}\n"
        f"{'users':>16}: {len(users):6d}\n"
        f"{'applications':>16}: {len(applications):6d}\n"
        f"{'services':>16}: {len(services):6d}\n"
        f"{'edge_servers':>16}: {len(edge_servers):6d}\n"
        f"{'base_stations':>16}: {len(base_stations):6d}\n"
    )

    # Check the there are no dangling agents
    assert all([len(user.communication_paths) > 0 for user in users]), "Some users are not connected to any application"
    assert all([len(app.services) > 0 for app in applications]), "Some applications are not connected to any service"
    assert all([service.application is not None for service in services]), "Some services are not connected to any application"
    assert len(users) == len(User.all()), "Extra users in component manager"
    assert len(applications) == len(Application.all()), "Extra applications in component manager"
    assert len(services) == len(Service.all()), "Extra services in component manager"
    assert len(edge_servers) == len(EdgeServer.all()), "Extra edge servers in component manager"
    assert len(base_stations) == len(BaseStation.all()), "Extra base stations in component manager"
    assert len(base_stations) == len(NetworkSwitch.all()), "Extra network switches in component manager"

    dataset = ComponentManager.export_scenario(save_to_file=True, file_name="geo_dataset_app_demo_inclass")
