# Carbon Aware EdgeSimPy

Some changes are out of tree, will need to be made a proper fork.

See:
- [Original EdgeSimPy](https://github.com/EdgeSimPy/EdgeSimPy)
- [Fork](https://github.com/AminAvan/ARL-RT-TS-EC/tree/main) with resource changes and helpful dataset generation examples.

## Most Relevant files:
- [`carbon_intensity.py`](carbon_intensity.py)
- [`resource_algo.py`](resource_algo.py)
- [`generate_geo_dataset.py`](generate_geo_dataset.py)

### Demo files
I am going to clean up the notebooks from demo shortly. Currently have:
- [`demo.ipynb`](demos/demo.ipynb)
- [`run_sim.py`](demos/run_sim.py)
- [`run_sim.ipynb`](demos/run_sim.ipynb)

### Comparing CarbonEdge Placements

**Standard:** ![CarbonEdge w/ Shutdown Allowed](demos/no_shutdown_serv.png)

**Shutdown Allowed:** ![CarbonEdge w/ Shutdown Allowed](demos/shutdown_serv.png)
