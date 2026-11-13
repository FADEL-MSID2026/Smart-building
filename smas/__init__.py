"""smas -- Collaborative energy management in a smart building with knowledge-based utility agents.

Sub-modules
-----------
physics     thermal (1R1C), lighting and EV models, weather and PV profiles
utility     quadratic comfort utility U = 100 - w D(p) - price p and its best response
cost        real grid cost (tariff, curvature, overrun penalty), supply response, welfare
problem     SlotProblem: one decision period, shared by every scenario
solvers     S1 selfish, S2 generalized Nash (bill sharing, certified), S4 social optimum
consensus   S3 distributed price consensus (in-memory engine, loss models, restart)
metrics     PoA, normalised loss, Jain, discomfort, durable convergence
agents      utility agents built from the knowledge base
simulation  day-long closed-loop simulation
comm        MQTT layer (messages, topics, dedup, neighbour table, S3 runtime on a real broker)
"""
__version__ = "0.1.0"
