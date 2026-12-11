"""Seeded synthetic teaching scenarios. NOT a map or policy of SJTU."""
import copy
import random


def scenario(seed=42, kind='normal', count=80):
    rng = random.Random(seed)
    nodes = {
        'S_E': dict(x=0, y=0, campus='A', label='东中转站'),
        'G_E': dict(x=100, y=0, campus='A', label='东通道'),
        'J': dict(x=400, y=0, campus='A', label='路口'),
        'D1': dict(x=600, y=0, campus='A', label='一号楼取餐架'),
        'D2': dict(x=600, y=100, campus='A', label='二号楼取餐架'),
        'D3': dict(x=600, y=-100, campus='A', label='三号楼取餐架'),
        'S_W': dict(x=900, y=0, campus='A', label='西中转站'),
        'G_W': dict(x=800, y=0, campus='A', label='西通道'),
        'B1': dict(x=50, y=50, campus='B', label='另一校区（不连通）'),
    }
    edges = [
        dict(a='S_E', b='G_E', metres=100, gate='east', delay_ms=10000),
        dict(a='G_E', b='J', metres=300),
        dict(a='J', b='D1', metres=200),
        # D2 looks close in Euclidean distance but requires a long detour.
        dict(a='J', b='D2', metres=850, speed_limit_mps=2),
        dict(a='J', b='D3', metres=300, speed_limit_mps=2),
        dict(a='D1', b='G_W', metres=200),
        dict(a='G_W', b='S_W', metres=100, gate='west', delay_ms=10000),
    ]
    riders = [dict(id=i, node='S_E' if i % 2 else 'S_W', capacity=3,
                   speed_mps=4, campuses=['A'], gates=['east', 'west'], vehicle='bike')
              for i in range(1, 9)]
    # A nearby unqualified resource exposes the need for eligibility screening.
    riders.append(dict(id=0, node='S_E', capacity=3, speed_mps=4,
                       campuses=['B'], gates=[], vehicle='bike'))
    if kind == 'gate_restricted':
        for r in riders[::2]:
            r['gates'] = ['west']
    orders = []
    for i in range(count):
        created = i * (9000 if kind == 'peak' else 20000) + rng.randrange(1000)
        cook = rng.randrange(60000, 180001)
        if kind == 'cook_delay' and i % 3 == 0:
            cook += 360000
        external = rng.randrange(60000, 120001)
        if kind == 'arrival_burst':
            # Fixed arrival waves: upstream delay is part of the scenario.
            wave = ((created + cook + 119999) // 120000) * 120000
            external = max(0, wave - created - cook)
        orders.append(dict(id=i + 1, station=rng.choice(['S_E', 'S_W']),
                           destination=rng.choice(['D1', 'D2', 'D3']),
                           created_ms=created, cook_ms=cook, external_ms=external,
                           deadline_ms=created + 660000))
    config = dict(name=f'synthetic_{kind}_seed_{seed}',
                  notice='合成教学路网和规则，不代表上海交通大学实际地图、准入政策或运营效果。',
                  seed=seed, nodes=nodes, edges=edges,
                  stations={'S_E': dict(servers=1, sort_ms=12000),
                            'S_W': dict(servers=1, sort_ms=12000)},
                  riders=riders, orders=orders, batch_ms=1000,
                  radius_m=1500, cell_size_m=500, load_penalty_m=500,
                  pickup_service_ms=5000, drop_service_ms=8000)
    if kind == 'offline':
        config['events'] = [dict(t=240000, type='rider_online', id=1, online=False),
                            dict(t=600000, type='rider_online', id=1, online=True)]
    return config


def ablation(config, feature):
    c = copy.deepcopy(config)
    if feature == 'extra_sorter':
        for s in c['stations'].values():
            s['servers'] += 1
    elif feature == 'batch_20ms':
        c['batch_ms'] = 20
    else:
        raise ValueError(feature)
    return c
