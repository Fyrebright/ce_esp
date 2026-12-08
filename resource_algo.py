import csv
import os
from datetime import timedelta
from random import sample

import networkx as nx
from ortools.linear_solver import pywraplp

from carbon_intensity import HistoricalFetcher, RealTimeFetcher
from edge_sim_py.components import Application, ContainerImage, ContainerLayer, EdgeServer, Service, Topology, User
from edge_sim_py.simulator import SUPPORTED_TIME_UNITS


def _print_user_requests(parameters):
    ts = str(parameters["current_step"])
    for user in User.all():
        req_apps = []
        for app_id, requested in user.making_requests.items():
            if requested.get(ts):
                req_apps += [f"{app_id} ({Application.find_by_id(int(app_id)).label})"]
        if len(req_apps) > 0:
            print(f"user({user.id}) requests: {req_apps}")


def _print_time_step(parameters):
    print(f"==== TIME STEP {parameters['current_step']} ====")


def _print_edge_server_status(parameters):
    print("---- EDGE SERVERS ----")
    for server in EdgeServer.all():
        server_metadata = {
            "server": server,
            "capacity": [server.cpu, server.memory, server.disk, server.processing_power],
            "demand": [server.cpu_demand, server.memory_demand, server.disk_demand, server.processing_power_demand],
            # "container_layers": [layer.id for layer in server.container_layers],
            "services": [service for service in server.services],
        }
        print(server_metadata)
        if server.cpu_demand > server.cpu or server.memory_demand > server.memory or server.disk_demand > server.disk:
            raise Exception(
                f"ERROR: Server {server.id} is over capacity! "
                f"CPU: {server.cpu_demand}/{server.cpu}, "
                f"Memory: {server.memory_demand}/{server.memory}, "
                f"Disk: {server.disk_demand}/{server.disk}"
            )


class BaselineRedeployer:
    """Implements paper baselines: latency_aware, energy_aware, and intensity_aware."""

    def __init__(
        self,
        policy: str = "latency_aware",
        carbon_fetcher_factory=HistoricalFetcher,
        energy_log_path=None,
        placement_log_path=None,
        cooldown_interval=1,
        tick_unit="seconds",
        tick_duration=1,
        latency_limit=None,
        cleanup_inactive=True,
    ):
        self.policy = policy
        self.latency_limit = latency_limit
        self.energy_log_path = energy_log_path
        # Reuse logging and fetcher setup from CarbonEdgeRedeployer
        self.helper = CarbonEdgeRedeployer(
            carbon_fetcher_factory=carbon_fetcher_factory,
            energy_log_path=energy_log_path,
            placement_log_path=placement_log_path,
            cooldown_interval=cooldown_interval,
            tick_unit=tick_unit,
            tick_duration=tick_duration,
            cleanup_inactive=cleanup_inactive,
        )

    @property
    def cleanup_inactive(self) -> bool:
        return self.helper.cleanup_inactive

    @cleanup_inactive.setter
    def cleanup_inactive(self, value: bool):
        self.helper.cleanup_inactive = value

    def __call__(self, parameters):
        current_step = parameters["current_step"]
        if current_step % self.helper.cooldown_interval != 0:
            return

        active_apps, users_by_app = self.helper._get_active_apps(current_step)
        for app_id in active_apps:
            if app_id not in self.helper.application_services:
                self.helper.application_services[app_id] = Application.find_by_id(app_id).services

        if self.cleanup_inactive:
            self.helper._remove_inactive_services(active_apps)

        servers = EdgeServer.all()
        carbon_intensities = {s.id: self.helper._get_server_ci(current_step, s) for s in servers}
        self.helper._record_energy(current_step, servers, carbon_intensities)
        if self.helper.energy_log_path and servers:
            self.helper._append_energy_log(self.helper.energy_log_path, self.helper.energy_log[-len(servers) :])
            self.helper.energy_log.clear()

        if not active_apps:
            return

        placement_log_rows = []
        for app_id in active_apps:
            user = users_by_app[app_id]
            services = self.helper.application_services[app_id]
            sla_ms = self.latency_limit if self.latency_limit is not None else user.delay_slas[str(app_id)]
            prev_sid = services[0].server.id if services[0].server else None

            latencies = {s.id: self.helper._calc_user_server_latency(user, s) for s in servers}
            feasible = [s for s in servers if latencies[s.id] <= sla_ms]
            infeasible = [s for s in servers if s not in feasible]

            def sort_key(s):
                if self.policy == "latency_aware":
                    return latencies[s.id]
                elif self.policy == "energy_aware":
                    return sum(s._get_energy_demand_delta(srv) for srv in services)
                elif self.policy == "intensity_aware":
                    return carbon_intensities[s.id]
                raise ValueError(f"Unknown policy: {self.policy}")

            feasible.sort(key=sort_key)
            infeasible.sort(key=sort_key)

            for target_server in feasible + infeasible:
                cpu_needed = sum(srv.cpu_demand for srv in services if srv.server != target_server)
                mem_needed = sum(srv.memory_demand for srv in services if srv.server != target_server)
                if (target_server.cpu - target_server.cpu_demand >= cpu_needed) and (
                    target_server.memory - target_server.memory_demand >= mem_needed
                ):
                    target_server.active = True
                    self.helper._provision_app_services(services, target_server=target_server)
                    coord = tuple(target_server.coordinates)
                    delay_ms = latencies[target_server.id]
                    placement_log_rows.append(
                        {
                            "time_step": current_step,
                            "app_id": app_id,
                            "server_id": target_server.id,
                            "server_active": int(target_server.active),
                            "server_carbon_intensity_g_per_kwh": carbon_intensities[target_server.id],
                            "server_coordinate": coord,
                            "server_zone_key": self.helper.carbon_fetchers[coord].zone_key,
                            "latency_ms": round(delay_ms, 2),
                            "sla_limit_ms": sla_ms,
                            "sla_violated": int(delay_ms > sla_ms),
                            "migrated": int(prev_sid is not None and prev_sid != target_server.id),
                        }
                    )
                    break

        if self.helper.placement_log_path:
            self.helper._append_placement_log(self.helper.placement_log_path, placement_log_rows)


class CarbonEdgeRedeployer:
    """Callable MILP carbon-aware placement algorithm with energy, placement, SLA, and migration logs."""

    ENERGY_LOG_FIELDS = (
        "time_step",
        "server_id",
        "active",
        "power_w",
        "energy_kwh",
        "carbon_intensity_g_per_kwh",
        "carbon_emissions_g",
        "server_coordinate",
        "server_zone_key",
    )

    PLACEMENT_LOG_FIELDS = (
        "time_step",
        "app_id",
        "server_id",
        "server_active",
        "server_carbon_intensity_g_per_kwh",
        "server_coordinate",
        "server_zone_key",
        "latency_ms",
        "sla_limit_ms",
        "sla_violated",
        "migrated",
    )

    def __init__(
        self,
        carbon_fetcher_factory=HistoricalFetcher,
        energy_log_path=None,
        placement_log_path=None,
        cooldown_interval=1,
        tick_unit="seconds",
        tick_duration=1,
        allow_shutdown_servers=False,
        cleanup_inactive=True,
        verbose=False,
    ):
        self.carbon_fetcher_factory = carbon_fetcher_factory
        self.carbon_fetchers = {}
        self.application_services = {}
        self.energy_log = []
        self.energy_log_path = energy_log_path
        self.placement_log_path = placement_log_path
        self.cooldown_interval = cooldown_interval
        self.allow_shutdown_servers = allow_shutdown_servers
        self.cleanup_inactive = cleanup_inactive
        self.verbose = verbose

        if tick_unit not in SUPPORTED_TIME_UNITS:
            raise Exception(f"Unsupported tick unit {tick_unit}. Supported tick units are {SUPPORTED_TIME_UNITS}.")

        seconds = tick_duration if tick_unit == "seconds" else 0
        microseconds = tick_duration if tick_unit == "microseconds" else 0
        milliseconds = tick_duration if tick_unit == "milliseconds" else 0
        minutes = tick_duration if tick_unit == "minutes" else 0

        if seconds + microseconds + milliseconds + minutes == 0:
            raise Exception("Tick duration attribute must be greater than zero.")

        self.tick_duration = timedelta(
            seconds=seconds, microseconds=microseconds, milliseconds=milliseconds, minutes=minutes
        ).total_seconds()

        if self.energy_log_path:
            directory = os.path.dirname(os.fspath(self.energy_log_path))
            if directory:
                os.makedirs(directory, exist_ok=True)
            open(self.energy_log_path, "w").close()
        if self.placement_log_path:
            directory = os.path.dirname(os.fspath(self.placement_log_path))
            if directory:
                os.makedirs(directory, exist_ok=True)
            open(self.placement_log_path, "w").close()

    def __call__(self, parameters):
        current_step = parameters["current_step"]

        # Always record energy & carbon intensity at full 5-minute granularity
        servers = EdgeServer.all()
        carbon_intensities = {server.id: self._get_server_ci(current_step, server) for server in servers}
        self._record_energy(current_step, servers, carbon_intensities)
        if self.energy_log_path and servers:
            self._append_energy_log(self.energy_log_path, self.energy_log)
            self.energy_log.clear()

        # Run MILP placement optimization every cooldown_interval ticks (e.g., 12 ticks = 1 hour)
        if current_step % self.cooldown_interval != 0:
            return

        if self.verbose:
            _print_time_step(parameters)

        active_apps, users_by_app = self._get_active_apps(current_step)
        for app_id in active_apps:
            if app_id not in self.application_services:
                self.application_services[app_id] = Application.find_by_id(app_id).services
        app_services = self.application_services

        if self.cleanup_inactive:
            self._remove_inactive_services(active_apps)

        servers = EdgeServer.all()
        carbon_intensities = {server.id: self._get_server_ci(current_step, server) for server in servers}
        self._record_energy(current_step, servers, carbon_intensities)
        if self.energy_log_path and servers:
            self._append_energy_log(self.energy_log_path, self.energy_log[-len(servers) :])
            self.energy_log.clear()

        if not active_apps:
            if self.allow_shutdown_servers:
                for server in servers:
                    if not server.services:
                        server.active = False
            return

        prev_app_server = {
            app_id: (app_services[app_id][0].server.id if app_services[app_id][0].server else None) for app_id in active_apps
        }

        feasible_servers = set()
        latency = {}
        slas = {app_id: users_by_app[app_id].delay_slas[str(app_id)] for app_id in active_apps}
        capacity = {}
        demand = {}
        baseline_power = {}
        current_power_state = {}
        app_power = {}

        for server in servers:
            server_id = server.id
            batch_services = [service for app_id in active_apps for service in app_services[app_id] if service.server == server]
            capacity[0, server_id] = server.cpu - server.cpu_demand + sum(service.cpu_demand for service in batch_services)
            capacity[1, server_id] = (
                server.memory - server.memory_demand + sum(service.memory_demand for service in batch_services)
            )
            capacity[2, server_id] = (
                server.disk
                - server.disk_demand
                + sum(server._get_disk_demand_delta(service=service) for service in batch_services)
            )

            baseline_power[server_id] = server.power_model_parameters["static_power_percentage"]
            current_power_state[server_id] = int(server.active)

            for app_id in active_apps:
                services = app_services[app_id]
                demand[0, app_id, server_id] = sum(service.cpu_demand for service in services)
                demand[1, app_id, server_id] = sum(service.memory_demand for service in services)
                demand[2, app_id, server_id] = sum(server._get_disk_demand_delta(service=service) for service in services)
                delay = self._calc_user_server_latency(users_by_app[app_id], server)
                latency[app_id, server_id] = delay
                if delay <= slas[app_id]:
                    feasible_servers.add(server_id)
                app_power[app_id, server_id] = sum(server._get_energy_demand_delta(service) for service in services)

        feasible_servers = list(feasible_servers)
        if self.verbose:
            print(f"Apps: {len(active_apps)}, Servers: {len(feasible_servers)}")

        solver = pywraplp.Solver.CreateSolver("SCIP")
        if solver is None:
            raise RuntimeError("Could not create the SCIP solver.")

        placement = {
            (app_id, server_id): solver.BoolVar(f"x[{app_id},{server_id}]")
            for app_id in active_apps
            for server_id in feasible_servers
        }
        server_on = {server_id: solver.BoolVar(f"y[{server_id}]") for server_id in feasible_servers}

        ## Constraints

        # Multi-dimensional resource constraint
        for resource_index in range(3):
            for server_id in feasible_servers:
                solver.Add(
                    solver.Sum(placement[app_id, server_id] * demand[resource_index, app_id, server_id] for app_id in active_apps)
                    <= server_on[server_id] * capacity[resource_index, server_id]
                )

        for app_id in active_apps:
            for server_id in feasible_servers:
                # Latency constraint
                solver.Add(placement[app_id, server_id] * latency[app_id, server_id] <= slas[app_id])
            # Placement constraint: each application must be placed on exactly one server
            solver.Add(solver.Sum(placement[app_id, server_id] for server_id in feasible_servers) == 1)

        # Power state consistency
        for server_id in feasible_servers:
            # An active server cannot be powered off during placement (e.g., to avoid service disruption)
            if not self.allow_shutdown_servers:
                solver.Add(current_power_state[server_id] <= server_on[server_id])
            for app_id in active_apps:
                # assignments require active servers
                solver.Add(placement[app_id, server_id] <= server_on[server_id])

        ## Objective (eqn 6)
        objective_terms = []
        for server_id in feasible_servers:
            intensity = carbon_intensities[server_id]
            # Server activation cost
            objective_terms.append(
                baseline_power[server_id] * intensity * (server_on[server_id] - current_power_state[server_id])
            )
            for app_id in active_apps:
                # Application operation cost
                objective_terms.append(app_power[app_id, server_id] * intensity * placement[app_id, server_id])

        solver.Minimize(solver.Sum(objective_terms))
        status = solver.Solve()

        placement_log_rows = []
        if status in (pywraplp.Solver.OPTIMAL, pywraplp.Solver.FEASIBLE):
            for server_id in feasible_servers:
                target_server = EdgeServer.find_by_id(server_id)
                target_server.active = server_on[server_id].solution_value() > 0.5

            if self.allow_shutdown_servers:
                for server in servers:
                    if server.id not in feasible_servers and not server.services:
                        server.active = False

            for app_id in active_apps:
                for server_id in feasible_servers:
                    if placement[app_id, server_id].solution_value() > 0.5:
                        target_server = EdgeServer.find_by_id(server_id)
                        self._provision_app_services(app_services[app_id], target_server=target_server, server_id=server_id)
                        server_coordinate = tuple(target_server.coordinates)
                        delay_ms = latency[app_id, server_id]
                        sla_ms = slas[app_id]
                        prev_sid = prev_app_server[app_id]
                        placement_log_rows.append(
                            {
                                "time_step": current_step,
                                "app_id": app_id,
                                "server_id": server_id,
                                "server_active": int(target_server.active),
                                "server_carbon_intensity_g_per_kwh": carbon_intensities[server_id],
                                "server_coordinate": server_coordinate,
                                "server_zone_key": self.carbon_fetchers[server_coordinate].zone_key,
                                "latency_ms": round(delay_ms, 2),
                                "sla_limit_ms": sla_ms,
                                "sla_violated": int(delay_ms > sla_ms),
                                "migrated": int(prev_sid is not None and prev_sid != server_id),
                            }
                        )
        elif self.verbose:
            print("No solution found.")

        if self.placement_log_path:
            self._append_placement_log(self.placement_log_path, placement_log_rows)

    def _get_active_apps(self, current_step):
        timestamp = str(current_step)
        users_by_app = {}
        active_app_count = 0
        for user in User.all():
            for app_id, requested in user.making_requests.items():
                if requested.get(timestamp):
                    active_app_count += 1
                    users_by_app[int(app_id)] = user
        if len(users_by_app) != active_app_count:
            raise AssertionError("An application cannot be active for multiple users in one timestep.")
        return list(users_by_app), users_by_app

    def _remove_inactive_services(self, active_apps):
        active_services = set()
        for app_id in active_apps:
            if app_id not in self.application_services:
                self.application_services[app_id] = Application.find_by_id(app_id).services
            active_services.update(self.application_services[app_id])
        for service in Service.all():
            if service not in active_services and service.server is not None:
                srv_host = service.server
                srv_host.services.remove(service)
                srv_host.cpu_demand -= service.cpu_demand
                srv_host.memory_demand -= service.memory_demand
                srv_host.disk_demand -= srv_host._get_disk_demand_delta(service=service)
                service.server = None

    def _get_server_ci(self, timestep, server):
        coordinate = tuple(server.coordinates)
        if coordinate not in self.carbon_fetchers:
            self.carbon_fetchers[coordinate] = self.carbon_fetcher_factory(coordinate=coordinate)
        seconds = (timestep - 1) * self.tick_duration
        ci, _ = self.carbon_fetchers[coordinate].fetch(seconds)
        return float(ci)

    def _record_energy(self, timestep, servers, carbon_intensities):
        for server in servers:
            power_w = float(server.get_power_consumption())
            tick_seconds = server.model.tick_duration
            energy_kwh = power_w * tick_seconds / 3_600_000
            intensity = carbon_intensities[server.id]
            server_coordinate = tuple(server.coordinates)
            self.energy_log.append(
                {
                    "time_step": timestep,
                    "server_id": server.id,
                    "active": int(server.active),
                    "power_w": power_w,
                    "energy_kwh": energy_kwh,
                    "carbon_intensity_g_per_kwh": intensity,
                    "carbon_emissions_g": energy_kwh * intensity,
                    "server_coordinate": server_coordinate,
                    "server_zone_key": self.carbon_fetchers[server_coordinate].zone_key,
                }
            )

    def _append_placement_log(self, log_path, rows):
        if not rows:
            return
        directory = os.path.dirname(os.fspath(log_path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        write_header = not os.path.exists(log_path) or os.path.getsize(log_path) == 0
        with open(log_path, "a", newline="", encoding="utf-8") as log_file:
            writer = csv.DictWriter(log_file, fieldnames=self.PLACEMENT_LOG_FIELDS)
            if write_header:
                writer.writeheader()
            writer.writerows(rows)

    def _append_energy_log(self, log_path, rows):
        if not rows:
            return
        directory = os.path.dirname(os.fspath(log_path))
        if directory:
            os.makedirs(directory, exist_ok=True)
        write_header = not os.path.exists(log_path) or os.path.getsize(log_path) == 0
        with open(log_path, "a", newline="", encoding="utf-8") as log_file:
            writer = csv.DictWriter(log_file, fieldnames=self.ENERGY_LOG_FIELDS)
            if write_header:
                writer.writeheader()
            writer.writerows(rows)

    def _calc_user_server_latency(self, user, server):
        delay = user.base_station.wireless_delay
        if user.base_station == server.base_station:
            return delay
        topology = Topology.first()
        path = nx.shortest_path(
            G=topology,
            source=user.base_station.network_switch,
            target=server.base_station.network_switch,
            weight="delay",
            method="dijkstra",
        )
        return delay + topology.calculate_path_delay(path=path)

    @staticmethod
    def _provision_app_services(services, target_server=None, server_id=None):
        if target_server is None:
            if server_id is None:
                raise ValueError("_provision_app_services requires target_server or server_id")
            target_server = EdgeServer.find_by_id(server_id)

        assert target_server.active, "target_server must be active before provisioning"
        for service in services:
            if service.server != target_server:
                service.provision(target_server=target_server)


carbon_edge_redeploy = CarbonEdgeRedeployer()
