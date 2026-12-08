""" Contains a server power model definition."""


from edge_sim_py.components.power_models.servers.server_power_model import ServerPowerModel


class LinearServerPowerModel(ServerPowerModel):
    """Server power model proposed in [1], which assumes a linear correlation between a server's power consumption and demand.

    [1] Anton Beloglazov, and Rajkumar Buyya, "Optimal Online Deterministic Algorithms and Adaptive Heuristics for Energy and
    Performance Efficient Dynamic Consolidation of Virtual Machines in Cloud Data Centers", Concurrency and Computation: Practice
    and Experience (CCPE), Volume 24, Issue 13, Pages: 1397-1420, John Wiley & Sons, Ltd, New York, USA, 2012
    """
    @classmethod
    def _calc_power_consumption(cls, device, cpu_utilization, memory_demand):
        static_power = (
                device.power_model_parameters["static_power_percentage"] * device.power_model_parameters["max_power_consumption"]
            )
        constant = (device.power_model_parameters["max_power_consumption"] - static_power) / 100

        memory_utilization = round((memory_demand / device.memory), 2)
        # considering both cpu & memory usages to calculate utilization for power consumption
        comprehensive_utilization = cpu_utilization + memory_utilization

        return static_power + (constant * (comprehensive_utilization * 100))
