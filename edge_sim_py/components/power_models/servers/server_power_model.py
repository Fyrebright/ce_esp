"""Contains a server power model definition."""


class ServerPowerModel:
    """Base for server power models that calculates current energy demand and the energy for a specified amount of demand"""

    @classmethod
    def _calc_power_consumption(cls, device, cpu_utilization, memory_demand):
        raise NotImplementedError(f"Need to calculate power consumption for {cls.__name__}")

    @classmethod
    def get_power_consumption(cls, device: object) -> float:
        """Gets the current power consumption of a server.

        Args:
            device (object): Server whose power consumption will be computed.

        Returns:
            power_consumption (float): Server's power consumption.
        """
        if device.active:
            power_consumption = cls._calc_power_consumption(device, device.total_cpu_utilization, device.memory_demand)
        else:
            power_consumption = 0

        return power_consumption

    @classmethod
    def get_power_consumption_demand(cls, device: object, percent_cpu_utilization, memory_demand) -> float:
        """Gets the power consumption of a server u

        Args:
            device (object): Server whose power consumption will be computed.

        Returns:
            power_consumption (float): Server's power consumption.
        """
        if device.active:
            power_consumption = cls._calc_power_consumption(device, percent_cpu_utilization, memory_demand)
        else:
            power_consumption = 0

        return power_consumption
