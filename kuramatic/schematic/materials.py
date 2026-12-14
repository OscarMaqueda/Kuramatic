"""Placed blocks -> the items you need to build them."""
from __future__ import annotations

from .. import mcdata

NOT_ITEMS = {
    'air', 'cave_air', 'void_air', 'structure_void', 'moving_piston', 'piston_head', 'fire',
    'soul_fire', 'nether_portal', 'end_portal', 'end_gateway', 'bubble_column', 'frosted_ice',
    'barrier', 'light',
}
UPPER_HALF = ('_door', 'sunflower', 'lilac', 'rose_bush', 'peony', 'tall_grass', 'large_fern',
              'pitcher_plant', 'small_dripleaf', 'tall_seagrass', 'tall_dry_grass')
ITEM_OF = {
    'redstone_wire': 'redstone', 'tripwire': 'string', 'carrots': 'carrot', 'potatoes': 'potato',
    'beetroots': 'beetroot_seeds', 'wheat': 'wheat_seeds', 'cocoa': 'cocoa_beans',
    'sweet_berry_bush': 'sweet_berries', 'melon_stem': 'melon_seeds',
    'attached_melon_stem': 'melon_seeds', 'pumpkin_stem': 'pumpkin_seeds',
    'attached_pumpkin_stem': 'pumpkin_seeds', 'kelp_plant': 'kelp', 'cave_vines': 'glow_berries',
    'cave_vines_plant': 'glow_berries', 'twisting_vines_plant': 'twisting_vines',
    'weeping_vines_plant': 'weeping_vines', 'bamboo_sapling': 'bamboo',
    'big_dripleaf_stem': 'big_dripleaf', 'torchflower_crop': 'torchflower_seeds',
    'pitcher_crop': 'pitcher_pod', 'powder_snow': 'powder_snow_bucket', 'water_cauldron': 'cauldron',
    'lava_cauldron': 'cauldron', 'powder_snow_cauldron': 'cauldron', 'tall_seagrass': 'seagrass',
    'farmland': 'dirt',
}
COUNT_PROPERTY = ('candles', 'pickles', 'eggs', 'layers', 'flower_amount', 'segment_amount')
WALL_SUFFIXES = (('_wall_hanging_sign', '_hanging_sign'), ('_wall_sign', '_sign'),
                 ('_wall_banner', '_banner'), ('_wall_torch', '_torch'), ('wall_torch', 'torch'),
                 ('_wall_head', '_head'), ('_wall_skull', '_skull'), ('_wall_fan', '_fan'))
# Only obtainable in creative. Exact names: a prefix like "light" would also catch light_blue_wool.
CREATIVE = {'command_block', 'chain_command_block', 'repeating_command_block', 'structure_block',
            'structure_void', 'jigsaw', 'barrier', 'light', 'debug_stick', 'test_block',
            'test_instance_block', 'spawner', 'trial_spawner', 'vault', 'reinforced_deepslate',
            'budding_amethyst', 'end_portal_frame', 'bedrock', 'petrified_oak_slab', 'player_head',
            'infested_stone'}
UNSTACKABLE = ('_bed', '_bucket', 'shulker_box', 'cake', 'decorated_pot')
STACK_16 = ('_sign', '_banner', 'snowball', 'egg', 'ender_pearl', 'honey_bottle')


def items_for(state: str) -> list[tuple[str, int]]:
    """[(item id, count)] needed for one placed block state (modern names)."""
    name, props = mcdata.parse_state(state)
    ns, _, n = name.partition(':')
    if n in NOT_ITEMS:
        return []
    if n in ('water', 'lava'):
        return [(f'minecraft:{n}_bucket', 1)] if props.get('level', '0') == '0' else []
    if props.get('half') == 'upper' and n.endswith(UPPER_HALF):
        return []
    if n.endswith('_bed') and props.get('part') == 'head':
        return []
    if n.startswith('potted_'):
        plant = n[len('potted_'):]
        plant = {'azalea_bush': 'azalea', 'flowering_azalea_bush': 'flowering_azalea'}.get(plant, plant)
        return [('minecraft:flower_pot', 1), (f'{ns}:{plant}', 1)]
    count = 1
    if n.endswith('_slab') and props.get('type') == 'double':
        count = 2
    for p in COUNT_PROPERTY:
        if p in props and props[p].isdigit():
            count = int(props[p])
    n = ITEM_OF.get(n, n)
    for a, b in WALL_SUFFIXES:
        if n.endswith(a):
            n = n[:-len(a)] + b
            break
    if ns == 'create' and n.endswith('_belt_funnel'):
        n = n.replace('_belt_funnel', '_funnel')
    return [(f'{ns}:{n}', count)]


def stack_size(item: str) -> int:
    n = item.partition(':')[2]
    if n.endswith(UNSTACKABLE):
        return 1
    if n.endswith(STACK_16):
        return 16
    return 64


def is_creative(item: str) -> bool:
    n = item.partition(':')[2]
    return n in CREATIVE or n.startswith(('creative_', 'infested_'))


def material_list(state_counts: dict[str, int]) -> list[dict]:
    totals: dict[str, int] = {}
    for state, n in state_counts.items():
        for item, k in items_for(state):
            totals[item] = totals.get(item, 0) + n * k
    out = []
    for item, count in sorted(totals.items(), key=lambda x: (-x[1], x[0])):
        out.append({'item': item, 'count': count, 'stack': stack_size(item),
                    'creative': is_creative(item)})
    return out
