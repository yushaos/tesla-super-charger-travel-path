from __future__ import annotations

import json
import math
import time
from heapq import heappop, heappush
from functools import lru_cache
from pathlib import Path
from typing import Any


EARTH_RADIUS_MILES = 3958.7613
DEFAULT_MIN_PERCENT = 98.0
DEFAULT_MAX_LEG_MILES = 160.0
DEFAULT_START_LABEL = "Albuquerque, NM"
DEFAULT_START = {
    "label": DEFAULT_START_LABEL,
    "latitude": 35.0844,
    "longitude": -106.6504,
}

AREA_CHOICES = [
    {"id": "usa_canada_mainland", "label": "USA + Canada mainland"},
    {"id": "usa_contiguous", "label": "USA contiguous"},
    {"id": "canada", "label": "Canada"},
    {"id": "north_america", "label": "North America"},
    {"id": "all", "label": "All stations"},
]

US_NON_CONTIGUOUS = {"AK", "HI", "PR", "GU", "VI", "AS", "MP"}
NORTH_AMERICA_COUNTRIES = {"USA", "Canada", "Mexico"}


def haversine_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    lat1_rad = math.radians(lat1)
    lat2_rad = math.radians(lat2)
    delta_lat = math.radians(lat2 - lat1)
    delta_lon = math.radians(lon2 - lon1)
    chord = (
        math.sin(delta_lat / 2) ** 2
        + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(delta_lon / 2) ** 2
    )
    return 2 * EARTH_RADIUS_MILES * math.asin(min(1, math.sqrt(chord)))


def approx_miles(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    mean_lat = math.radians((lat1 + lat2) / 2)
    x = (lon2 - lon1) * math.cos(mean_lat) * 69.172
    y = (lat2 - lat1) * 68.993
    return math.hypot(x, y)


@lru_cache(maxsize=4)
def load_stations(data_path: str) -> tuple[dict[str, Any], ...]:
    raw_stations = json.loads(Path(data_path).read_text(encoding="utf-8"))
    stations: list[dict[str, Any]] = []

    for raw in raw_stations:
        gps = raw.get("gps") or {}
        latitude = gps.get("latitude")
        longitude = gps.get("longitude")
        if latitude is None or longitude is None:
            continue

        address = raw.get("address") or {}
        stations.append(
            {
                "id": str(raw.get("id", raw.get("locationId", ""))),
                "locationId": raw.get("locationId"),
                "name": raw.get("name") or "Unnamed station",
                "status": raw.get("status") or "UNKNOWN",
                "latitude": float(latitude),
                "longitude": float(longitude),
                "street": address.get("street") or "",
                "city": address.get("city") or "",
                "state": address.get("state") or "",
                "zip": address.get("zip") or "",
                "country": address.get("country") or "",
                "region": address.get("region") or "",
                "stallCount": raw.get("stallCount") or 0,
                "powerKilowatt": raw.get("powerKilowatt") or 0,
                "dateOpened": raw.get("dateOpened") or "",
                "facilityName": raw.get("facilityName") or "",
            }
        )

    return tuple(stations)


def _normalize_text(value: str) -> str:
    return "".join(char.lower() for char in value if char.isalnum())


def _parse_coordinate_pair(value: str) -> dict[str, Any] | None:
    cleaned = value.replace(";", ",")
    pieces = [piece.strip() for piece in cleaned.split(",")]
    if len(pieces) != 2:
        return None

    try:
        latitude = float(pieces[0])
        longitude = float(pieces[1])
    except ValueError:
        return None

    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        return None

    return {"label": f"{latitude:.5f}, {longitude:.5f}", "latitude": latitude, "longitude": longitude}


def resolve_start_location(start_location: str, stations: list[dict[str, Any]]) -> dict[str, Any]:
    requested = (start_location or DEFAULT_START_LABEL).strip()
    if not requested:
        return dict(DEFAULT_START)

    coordinates = _parse_coordinate_pair(requested)
    if coordinates:
        return coordinates

    normalized = _normalize_text(requested)
    known_locations = {
        _normalize_text(DEFAULT_START_LABEL): DEFAULT_START,
        _normalize_text("Albuquerque New Mexico"): DEFAULT_START,
    }
    if normalized in known_locations:
        return dict(known_locations[normalized])

    exact_matches: list[dict[str, Any]] = []
    partial_matches: list[dict[str, Any]] = []
    for station in stations:
        fields = [
            station["name"],
            f"{station['city']} {station['state']}",
            f"{station['city']} {station['state']} {station['country']}",
            f"{station['street']} {station['city']} {station['state']}",
        ]
        normalized_fields = [_normalize_text(field) for field in fields if field]
        if normalized in normalized_fields:
            exact_matches.append(station)
        elif any(normalized and normalized in field for field in normalized_fields):
            partial_matches.append(station)

    match = exact_matches[0] if exact_matches else partial_matches[0] if partial_matches else None
    if match:
        return {
            "label": f"Near {match['name']}",
            "latitude": match["latitude"],
            "longitude": match["longitude"],
        }

    fallback = dict(DEFAULT_START)
    fallback["warning"] = f"Start location '{requested}' was not recognized; using {DEFAULT_START_LABEL}."
    return fallback


def _is_contiguous_usa(station: dict[str, Any]) -> bool:
    return station["country"] == "USA" and station["state"] not in US_NON_CONTIGUOUS


def _matches_area(station: dict[str, Any], area: str) -> bool:
    country = station["country"]
    if area == "all":
        return True
    if area == "canada":
        return country == "Canada"
    if area == "usa_contiguous":
        return _is_contiguous_usa(station)
    if area == "north_america":
        return country in NORTH_AMERICA_COUNTRIES

    if country == "Canada":
        return True
    return _is_contiguous_usa(station)


def filter_stations(stations: list[dict[str, Any]], area: str) -> list[dict[str, Any]]:
    return [
        station
        for station in stations
        if station["status"] == "OPEN" and _matches_area(station, area)
    ]


def _push_near_distance(distances: list[float], distance: float) -> None:
    if distance >= distances[-1]:
        return
    insert_at = len(distances) - 1
    while insert_at > 0 and distance < distances[insert_at - 1]:
        distances[insert_at] = distances[insert_at - 1]
        insert_at -= 1
    distances[insert_at] = distance


def isolation_scores(stations: list[dict[str, Any]], neighbor_count: int = 5) -> list[float]:
    station_count = len(stations)
    if station_count <= 1:
        return [0.0] * station_count

    keep = max(1, min(neighbor_count, station_count - 1))
    nearest = [[float("inf")] * keep for _ in stations]

    for left_index in range(station_count - 1):
        left = stations[left_index]
        for right_index in range(left_index + 1, station_count):
            right = stations[right_index]
            distance = approx_miles(
                left["latitude"],
                left["longitude"],
                right["latitude"],
                right["longitude"],
            )
            _push_near_distance(nearest[left_index], distance)
            _push_near_distance(nearest[right_index], distance)

    return [distances[-1] if math.isfinite(distances[-1]) else distances[0] for distances in nearest]


def choose_station_subset(
    stations: list[dict[str, Any]], min_percent: float, max_leg_miles: float
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[float]]:
    station_count = len(stations)
    if station_count == 0:
        return [], [], []

    target_count = max(1, math.ceil(station_count * min_percent / 100))
    allowed_skip_count = max(0, station_count - target_count)
    if allowed_skip_count == 0:
        return stations, [], [0.0] * station_count

    scores = isolation_scores(stations)
    ranked_indices = sorted(
        range(station_count),
        key=lambda index: (scores[index], stations[index]["latitude"]),
        reverse=True,
    )
    skipped_indices = set(ranked_indices[:allowed_skip_count])
    selected = [station for index, station in enumerate(stations) if index not in skipped_indices]
    skipped = [station for index, station in enumerate(stations) if index in skipped_indices]

    return selected, skipped, scores


def insertion_cycle_order(points: list[dict[str, Any]], start: dict[str, Any]) -> list[dict[str, Any]]:
    point_count = len(points)
    if point_count <= 1:
        return points[:]

    start_distances = [
        approx_miles(start["latitude"], start["longitude"], point["latitude"], point["longitude"])
        for point in points
    ]
    first_index = max(range(point_count), key=lambda index: start_distances[index])
    route_indices = [first_index]
    remaining = set(range(point_count))
    remaining.remove(first_index)
    min_distance_to_route = start_distances[:]

    def point_distance(left_index: int, right_index: int) -> float:
        left = points[left_index]
        right = points[right_index]
        return approx_miles(left["latitude"], left["longitude"], right["latitude"], right["longitude"])

    for index in remaining:
        min_distance_to_route[index] = min(min_distance_to_route[index], point_distance(index, first_index))

    while remaining:
        next_index = max(remaining, key=lambda index: min_distance_to_route[index])
        best_position = 0
        best_delta = float("inf")

        for position in range(len(route_indices) + 1):
            previous_index = route_indices[position - 1] if position > 0 else None
            following_index = route_indices[position] if position < len(route_indices) else None

            previous_to_next = (
                point_distance(previous_index, next_index)
                if previous_index is not None
                else start_distances[next_index]
            )
            next_to_following = (
                point_distance(next_index, following_index)
                if following_index is not None
                else start_distances[next_index]
            )
            previous_to_following = (
                point_distance(previous_index, following_index)
                if previous_index is not None and following_index is not None
                else start_distances[following_index if previous_index is None else previous_index]
                if following_index is not None or previous_index is not None
                else 0.0
            )
            delta = previous_to_next + next_to_following - previous_to_following
            if delta < best_delta:
                best_delta = delta
                best_position = position

        route_indices.insert(best_position, next_index)
        remaining.remove(next_index)

        for index in remaining:
            distance = point_distance(index, next_index)
            if distance < min_distance_to_route[index]:
                min_distance_to_route[index] = distance

    return [points[index] for index in route_indices]


def nearest_neighbor_order(points: list[dict[str, Any]], start: dict[str, Any]) -> list[dict[str, Any]]:
    remaining = set(range(len(points)))
    ordered: list[dict[str, Any]] = []
    current_latitude = start["latitude"]
    current_longitude = start["longitude"]

    while remaining:
        nearest_index = min(
            remaining,
            key=lambda index: approx_miles(
                current_latitude,
                current_longitude,
                points[index]["latitude"],
                points[index]["longitude"],
            ),
        )
        point = points[nearest_index]
        ordered.append(point)
        remaining.remove(nearest_index)
        current_latitude = point["latitude"]
        current_longitude = point["longitude"]

    return ordered


def clustered_cycle_route_order(
    stations: list[dict[str, Any]], start: dict[str, Any], max_leg_miles: float
) -> list[dict[str, Any]]:
    if len(stations) <= 400:
        return insertion_cycle_order(stations, start)

    cell_size_degrees = max(1.0, min(3.0, max_leg_miles / 70.0))
    buckets: dict[tuple[int, int], list[dict[str, Any]]] = {}
    for station in stations:
        key = (
            math.floor(station["latitude"] / cell_size_degrees),
            math.floor(station["longitude"] / cell_size_degrees),
        )
        buckets.setdefault(key, []).append(station)

    cells: list[dict[str, Any]] = []
    for key, bucket_stations in buckets.items():
        cells.append(
            {
                "key": key,
                "latitude": sum(station["latitude"] for station in bucket_stations) / len(bucket_stations),
                "longitude": sum(station["longitude"] for station in bucket_stations) / len(bucket_stations),
                "stations": bucket_stations,
            }
        )

    ordered_cells = insertion_cycle_order(cells, start)
    route: list[dict[str, Any]] = []
    current = start
    for cell in ordered_cells:
        ordered_bucket = nearest_neighbor_order(cell["stations"], current)
        route.extend(ordered_bucket)
        current = ordered_bucket[-1]

    return route


def improve_long_legs(
    route: list[dict[str, Any]], start: dict[str, Any], passes: int = 3, candidate_edges: int = 80
) -> list[dict[str, Any]]:
    if len(route) < 4:
        return route

    improved_route = route[:]

    def node_at(position: int) -> dict[str, Any]:
        if position == 0 or position == len(improved_route) + 1:
            return start
        return improved_route[position - 1]

    def distance_between(left_position: int, right_position: int) -> float:
        left = node_at(left_position)
        right = node_at(right_position)
        return approx_miles(left["latitude"], left["longitude"], right["latitude"], right["longitude"])

    for _ in range(passes):
        edge_count = len(improved_route) + 1
        longest_edges = sorted(
            range(edge_count), key=lambda edge: distance_between(edge, edge + 1), reverse=True
        )[: min(candidate_edges, edge_count)]
        changed = False

        for long_edge in longest_edges:
            best_gain = 0.0
            best_pair: tuple[int, int] | None = None

            for other_edge in range(edge_count):
                if abs(long_edge - other_edge) <= 1:
                    continue
                if {long_edge, other_edge} == {0, edge_count - 1}:
                    continue

                left_edge, right_edge = sorted((long_edge, other_edge))
                old_distance = distance_between(left_edge, left_edge + 1) + distance_between(
                    right_edge, right_edge + 1
                )
                new_distance = distance_between(left_edge, right_edge) + distance_between(
                    left_edge + 1, right_edge + 1
                )
                gain = old_distance - new_distance
                if gain > best_gain:
                    best_gain = gain
                    best_pair = (left_edge, right_edge)

            if best_pair and best_gain > 0.5:
                left_edge, right_edge = best_pair
                improved_route[left_edge:right_edge] = reversed(improved_route[left_edge:right_edge])
                changed = True

        if not changed:
            break

    return improved_route


def build_constrained_graph(
    stations: list[dict[str, Any]], start: dict[str, Any], max_leg_miles: float
) -> list[list[tuple[int, float]]]:
    nodes = [start, *stations]
    adjacency: list[list[tuple[int, float]]] = [[] for _ in nodes]
    if len(nodes) <= 1:
        return adjacency

    cell_size = max(0.35, max_leg_miles / 69.0)
    neighbor_range = 8
    buckets: dict[tuple[int, int], list[int]] = {}

    for index, node in enumerate(nodes):
        key = (
            math.floor(node["latitude"] / cell_size),
            math.floor(node["longitude"] / cell_size),
        )
        buckets.setdefault(key, []).append(index)

    for index, node in enumerate(nodes):
        center_key = (
            math.floor(node["latitude"] / cell_size),
            math.floor(node["longitude"] / cell_size),
        )
        for lat_offset in range(-neighbor_range, neighbor_range + 1):
            for lon_offset in range(-neighbor_range, neighbor_range + 1):
                nearby = buckets.get((center_key[0] + lat_offset, center_key[1] + lon_offset), [])
                for other_index in nearby:
                    if other_index <= index:
                        continue
                    other = nodes[other_index]
                    distance = haversine_miles(
                        node["latitude"],
                        node["longitude"],
                        other["latitude"],
                        other["longitude"],
                    )
                    if distance <= max_leg_miles:
                        adjacency[index].append((other_index, distance))
                        adjacency[other_index].append((index, distance))

    return adjacency


def connected_component(adjacency: list[list[tuple[int, float]]], start_node: int = 0) -> set[int]:
    seen = {start_node}
    stack = [start_node]
    while stack:
        node = stack.pop()
        for neighbor, _ in adjacency[node]:
            if neighbor not in seen:
                seen.add(neighbor)
                stack.append(neighbor)
    return seen


def minimum_spanning_tree(
    adjacency: list[list[tuple[int, float]]], allowed_nodes: set[int]
) -> dict[int, list[tuple[int, float]]]:
    tree = {node: [] for node in allowed_nodes}
    if not allowed_nodes:
        return tree

    visited = {0}
    heap: list[tuple[float, int, int]] = []
    for neighbor, distance in adjacency[0]:
        if neighbor in allowed_nodes:
            heappush(heap, (distance, 0, neighbor))

    while heap and len(visited) < len(allowed_nodes):
        distance, parent, node = heappop(heap)
        if node in visited:
            continue

        visited.add(node)
        tree[parent].append((node, distance))
        tree[node].append((parent, distance))

        for neighbor, next_distance in adjacency[node]:
            if neighbor in allowed_nodes and neighbor not in visited:
                heappush(heap, (next_distance, node, neighbor))

    return tree


def prune_remote_leaves(
    tree: dict[int, list[tuple[int, float]]], skip_count: int
) -> tuple[dict[int, list[tuple[int, float]]], list[int]]:
    pruned_tree = {node: edges[:] for node, edges in tree.items()}
    skipped_nodes: list[int] = []

    for _ in range(max(0, skip_count)):
        leaf_choices = []
        for node, edges in pruned_tree.items():
            if node != 0 and len(edges) == 1:
                leaf_choices.append((edges[0][1], node, edges[0][0]))
        if not leaf_choices:
            break

        _, leaf, parent = max(leaf_choices)
        pruned_tree[parent] = [(neighbor, distance) for neighbor, distance in pruned_tree[parent] if neighbor != leaf]
        pruned_tree.pop(leaf, None)
        skipped_nodes.append(leaf)

    return pruned_tree, skipped_nodes


def tree_nodes(tree: dict[int, list[tuple[int, float]]]) -> set[int]:
    return set(tree)


def station_city_key(station: dict[str, Any]) -> tuple[str, str, str]:
    city = _normalize_text(station["city"] or station["name"])
    return (_normalize_text(station["country"]), _normalize_text(station["state"]), city)


def city_grouped_goal_order(
    station_nodes: set[int], candidates: list[dict[str, Any]], start: dict[str, Any]
) -> list[int]:
    groups: dict[tuple[str, str, str], list[int]] = {}
    for node in station_nodes:
        station = candidates[node - 1]
        groups.setdefault(station_city_key(station), []).append(node)

    group_points: list[dict[str, Any]] = []
    for key, nodes in groups.items():
        group_stations = [candidates[node - 1] for node in nodes]
        group_points.append(
            {
                "key": key,
                "nodes": nodes,
                "latitude": sum(station["latitude"] for station in group_stations) / len(group_stations),
                "longitude": sum(station["longitude"] for station in group_stations) / len(group_stations),
            }
        )

    ordered_groups = insertion_cycle_order(group_points, start)
    goal_nodes: list[int] = []
    current: dict[str, Any] = start

    for group in ordered_groups:
        station_points = [
            {
                "node": node,
                "latitude": candidates[node - 1]["latitude"],
                "longitude": candidates[node - 1]["longitude"],
            }
            for node in group["nodes"]
        ]
        ordered_stations = nearest_neighbor_order(station_points, current)
        goal_nodes.extend(point["node"] for point in ordered_stations)
        if ordered_stations:
            current = ordered_stations[-1]

    return goal_nodes


def tree_path_between(tree: dict[int, list[tuple[int, float]]], start_node: int, end_node: int) -> list[int]:
    if start_node == end_node:
        return [start_node]

    parents: dict[int, int | None] = {start_node: None}
    stack = [start_node]
    while stack:
        node = stack.pop()
        for neighbor, _ in tree.get(node, []):
            if neighbor in parents:
                continue
            parents[neighbor] = node
            if neighbor == end_node:
                stack.clear()
                break
            stack.append(neighbor)

    if end_node not in parents:
        return [start_node]

    path = [end_node]
    node = end_node
    while parents[node] is not None:
        node = parents[node]
        path.append(node)
    return list(reversed(path))


def city_preferred_tree_path(
    tree: dict[int, list[tuple[int, float]]], goal_nodes: list[int]
) -> list[int]:
    if not goal_nodes:
        return [0]

    goal_set = set(goal_nodes)
    visited_goals: set[int] = set()
    path = [0]
    current_node = 0

    for goal_node in goal_nodes:
        if goal_node in visited_goals or goal_node not in tree:
            continue

        segment = tree_path_between(tree, current_node, goal_node)
        for node in segment[1:]:
            path.append(node)
            if node in goal_set:
                visited_goals.add(node)
        current_node = path[-1]

    for node in tree_path_between(tree, current_node, 0)[1:]:
        path.append(node)

    return path


def shortest_graph_path(
    adjacency: list[list[tuple[int, float]]],
    source: int,
    target: int,
    candidates: list[dict[str, Any]],
    start: dict[str, Any],
    allowed_nodes: set[int],
) -> list[int]:
    if source == target:
        return [source]

    for neighbor, _ in adjacency[source]:
        if neighbor == target and neighbor in allowed_nodes:
            return [source, target]

    def node_data(node: int) -> dict[str, Any]:
        return start if node == 0 else candidates[node - 1]

    target_data = node_data(target)
    queue: list[tuple[float, float, int]] = [(0.0, 0.0, source)]
    best_distance = {source: 0.0}
    parent: dict[int, int | None] = {source: None}

    while queue:
        _, distance_so_far, node = heappop(queue)
        if node == target:
            break
        if distance_so_far > best_distance.get(node, float("inf")):
            continue

        for neighbor, edge_distance in adjacency[node]:
            if neighbor not in allowed_nodes:
                continue
            next_distance = distance_so_far + edge_distance
            if next_distance >= best_distance.get(neighbor, float("inf")):
                continue

            neighbor_data = node_data(neighbor)
            heuristic = haversine_miles(
                neighbor_data["latitude"],
                neighbor_data["longitude"],
                target_data["latitude"],
                target_data["longitude"],
            )
            best_distance[neighbor] = next_distance
            parent[neighbor] = node
            heappush(queue, (next_distance + heuristic, next_distance, neighbor))

    if target not in parent:
        return [source]

    path = [target]
    node = target
    while parent[node] is not None:
        node = parent[node]
        path.append(node)
    return list(reversed(path))


def city_preferred_graph_path(
    adjacency: list[list[tuple[int, float]]],
    goal_nodes: list[int],
    candidates: list[dict[str, Any]],
    start: dict[str, Any],
    allowed_nodes: set[int],
) -> list[int]:
    path = [0]
    current_node = 0
    visited_goals: set[int] = set()
    goal_set = set(goal_nodes)

    for goal_node in goal_nodes:
        if goal_node in visited_goals or goal_node not in allowed_nodes:
            continue

        segment = shortest_graph_path(adjacency, current_node, goal_node, candidates, start, allowed_nodes)
        for node in segment[1:]:
            path.append(node)
            if node in goal_set:
                visited_goals.add(node)
        current_node = path[-1]

    for node in shortest_graph_path(adjacency, current_node, 0, candidates, start, allowed_nodes)[1:]:
        path.append(node)

    return path


def tree_walk_path(tree: dict[int, list[tuple[int, float]]], start_node: int = 0) -> list[int]:
    path = [start_node]

    def sorted_children(node: int, parent: int | None) -> list[int]:
        children = [neighbor for neighbor, _ in tree.get(node, []) if neighbor != parent]
        return sorted(children, key=lambda child: (len(tree.get(child, [])), child))

    stack: list[tuple[int, int | None, list[int], int]] = [
        (start_node, None, sorted_children(start_node, None), 0)
    ]
    while stack:
        node, parent, children, child_index = stack[-1]
        if child_index >= len(children):
            stack.pop()
            if stack:
                path.append(stack[-1][0])
            continue

        child = children[child_index]
        stack[-1] = (node, parent, children, child_index + 1)
        path.append(child)
        stack.append((child, node, sorted_children(child, node), 0))

    return path


def _station_payload(station: dict[str, Any], order: int, previous_distance: float) -> dict[str, Any]:
    return {
        "order": order,
        "id": station["id"],
        "locationId": station["locationId"],
        "name": station["name"],
        "latitude": station["latitude"],
        "longitude": station["longitude"],
        "street": station["street"],
        "city": station["city"],
        "state": station["state"],
        "country": station["country"],
        "stallCount": station["stallCount"],
        "powerKilowatt": station["powerKilowatt"],
        "dateOpened": station["dateOpened"],
        "facilityName": station["facilityName"],
        "distanceFromPreviousMiles": round(previous_distance, 1),
    }


def _pass_through_payload(station: dict[str, Any], leg_distance: float) -> dict[str, Any]:
    return {
        "id": station["id"],
        "name": station["name"],
        "latitude": station["latitude"],
        "longitude": station["longitude"],
        "city": station["city"],
        "state": station["state"],
        "country": station["country"],
        "distanceFromPreviousMiles": round(leg_distance, 1),
    }


def _skipped_payload(station: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": station["id"],
        "name": station["name"],
        "latitude": station["latitude"],
        "longitude": station["longitude"],
        "city": station["city"],
        "state": station["state"],
        "country": station["country"],
        "stallCount": station["stallCount"],
        "powerKilowatt": station["powerKilowatt"],
    }


def calculate_route(
    data_path: str | Path,
    min_percent: float = DEFAULT_MIN_PERCENT,
    max_leg_miles: float = DEFAULT_MAX_LEG_MILES,
    start_location: str = DEFAULT_START_LABEL,
    area: str = "usa_canada_mainland",
) -> dict[str, Any]:
    started_at = time.perf_counter()
    min_percent = max(1.0, min(100.0, float(min_percent)))
    max_leg_miles = max(1.0, float(max_leg_miles))
    area_ids = {choice["id"] for choice in AREA_CHOICES}
    if area not in area_ids:
        area = "usa_canada_mainland"

    all_stations = list(load_stations(str(data_path)))
    candidates = filter_stations(all_stations, area)
    start = resolve_start_location(start_location, candidates or all_stations)
    adjacency = build_constrained_graph(candidates, start, max_leg_miles)
    reachable_nodes = connected_component(adjacency)
    reachable_station_indices = {node - 1 for node in reachable_nodes if node > 0}
    unreachable_by_limit = [
        station for index, station in enumerate(candidates) if index not in reachable_station_indices
    ]
    reachable_stations = [
        station for index, station in enumerate(candidates) if index in reachable_station_indices
    ]

    target_count = math.ceil(len(candidates) * min_percent / 100) if candidates else 0
    reachable_nodes = {0, *{index + 1 for index in reachable_station_indices}}
    route_tree = minimum_spanning_tree(adjacency, reachable_nodes)
    reachable_tree_station_count = len(tree_nodes(route_tree) - {0})
    optional_skip_count = max(0, reachable_tree_station_count - target_count)
    route_tree, skipped_leaf_nodes = prune_remote_leaves(route_tree, optional_skip_count)
    skipped_leaf_stations = [candidates[node - 1] for node in skipped_leaf_nodes]
    station_nodes = tree_nodes(route_tree) - {0}
    goal_nodes = city_grouped_goal_order(station_nodes, candidates, start)
    node_path = city_preferred_graph_path(adjacency, goal_nodes, candidates, start, {0, *station_nodes})

    route_payload_by_id: dict[str, dict[str, Any]] = {}
    travel_path: list[dict[str, Any]] = [
        {"type": "start", "latitude": start["latitude"], "longitude": start["longitude"], "label": start["label"]}
    ]
    total_distance = 0.0
    longest_leg = 0.0
    legs_over_limit = 0
    visit_order = 0

    def node_payload(node: int) -> dict[str, Any]:
        if node == 0:
            return {"type": "start", "latitude": start["latitude"], "longitude": start["longitude"], "label": start["label"]}

        station = candidates[node - 1]
        if station["id"] in route_payload_by_id:
            leg_distance = haversine_miles(
                travel_path[-1]["latitude"],
                travel_path[-1]["longitude"],
                station["latitude"],
                station["longitude"],
            )
            return {"type": "passThrough", **_pass_through_payload(station, leg_distance)}

        return route_payload_by_id[station["id"]]

    for path_index, node in enumerate(node_path[1:], start=1):
        previous_node = node_path[path_index - 1]
        previous_source = start if previous_node == 0 else candidates[previous_node - 1]
        station = start if node == 0 else candidates[node - 1]
        leg_distance = haversine_miles(
            previous_source["latitude"],
            previous_source["longitude"],
            station["latitude"],
            station["longitude"],
        )
        total_distance += leg_distance
        longest_leg = max(longest_leg, leg_distance)
        if leg_distance > max_leg_miles:
            legs_over_limit += 1

        if node == 0:
            travel_path.append(
                {
                    "type": "start",
                    "latitude": start["latitude"],
                    "longitude": start["longitude"],
                    "label": start["label"],
                    "distanceFromPreviousMiles": round(leg_distance, 1),
                }
            )
            continue

        station = candidates[node - 1]
        if station["id"] not in route_payload_by_id:
            visit_order += 1
            route_payload_by_id[station["id"]] = _station_payload(station, visit_order, leg_distance)
        travel_path.append(node_payload(node))

    route_payload = sorted(route_payload_by_id.values(), key=lambda station: station["order"])
    skipped = [
        *unreachable_by_limit,
        *[station for station in skipped_leaf_stations if station["id"] not in {item["id"] for item in unreachable_by_limit}],
    ]
    return_leg = travel_path[-1].get("distanceFromPreviousMiles", 0.0) if len(travel_path) > 1 else 0.0
    warnings: list[str] = []
    if "warning" in start:
        warnings.append(start["warning"])
    if unreachable_by_limit:
        warnings.append(
            f"{len(unreachable_by_limit)} stations cannot be reached from the start using only legs of "
            f"{max_leg_miles:.0f} miles or less, so they were skipped."
        )
    if route_payload and len(route_payload) < target_count:
        warnings.append(
            f"The requested {min_percent:.1f}% coverage is impossible with a hard {max_leg_miles:.0f}-mile leg limit. "
            f"This route reaches {len(route_payload) / len(candidates) * 100:.2f}% of the selected area."
        )
    if legs_over_limit:
        warnings.append(
            f"{legs_over_limit} route legs are still longer than {max_leg_miles:.0f} miles; this indicates missing connector data."
        )
    if skipped_leaf_stations:
        warnings.append(f"Skipped {len(skipped_leaf_stations)} remote leaf stations while staying at or above the coverage target.")

    elapsed_ms = (time.perf_counter() - started_at) * 1000
    coverage_percent = (len(route_payload) / len(candidates) * 100) if candidates else 0.0

    return {
        "params": {
            "minPercent": min_percent,
            "maxLegMiles": max_leg_miles,
            "area": area,
            "startLocation": start_location,
        },
        "start": {
            "label": start["label"],
            "latitude": start["latitude"],
            "longitude": start["longitude"],
        },
        "summary": {
            "stationsConsidered": len(candidates),
            "stationsVisited": len(route_payload),
            "stationsSkipped": len(skipped),
            "coveragePercent": round(coverage_percent, 2),
            "distanceMiles": round(total_distance, 1),
            "longestLegMiles": round(longest_leg, 1),
            "returnLegMiles": round(return_leg, 1),
            "legsOverLimit": legs_over_limit,
            "travelLegs": max(0, len(travel_path) - 1),
            "calculationMs": round(elapsed_ms),
        },
        "route": route_payload,
        "travelPath": travel_path,
        "skipped": [_skipped_payload(station) for station in skipped],
        "warnings": warnings,
    }


def station_summary(data_path: str | Path) -> dict[str, Any]:
    stations = list(load_stations(str(data_path)))
    countries: dict[str, int] = {}
    for station in stations:
        if station["status"] != "OPEN":
            continue
        countries[station["country"]] = countries.get(station["country"], 0) + 1
    return {
        "totalStations": len(stations),
        "openStations": sum(countries.values()),
        "countries": countries,
        "areas": AREA_CHOICES,
        "defaults": {
            "minPercent": DEFAULT_MIN_PERCENT,
            "maxLegMiles": DEFAULT_MAX_LEG_MILES,
            "startLocation": DEFAULT_START_LABEL,
            "area": "usa_canada_mainland",
        },
    }


if __name__ == "__main__":
    default_data_path = Path(__file__).with_name("superchargers.json")
    result = calculate_route(default_data_path)
    print(json.dumps({"summary": result["summary"], "warnings": result["warnings"]}, indent=2))