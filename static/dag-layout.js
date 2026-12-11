const dagLayout = (() => {
  const nodeWidth = 220;
  const nodeHeight = 70;
  const rowGap = 92;
  const nodeGap = 42;

  function arrange(data) {
    const nodes = data.nodes.map(node => ({
      ...node, width: nodeWidth, height: Math.max(node.height || 0, nodeHeight), rank: 0, above: [], below: [],
    })).sort((a, b) => a.id - b.id);
    const byId = new Map(nodes.map(node => [node.id, node]));
    const edges = data.edges.map(edge => ({
      ...edge, source: byId.get(edge.from), target: byId.get(edge.to), lanes: [],
    })).filter(edge => edge.source && edge.target);
    for (const {source, target, redundant} of edges) {
      if (redundant) continue;
      source.above.push(target);
      target.below.push(source);
    }

    const seen = new Set();
    const components = [];
    for (const node of nodes) {
      if (seen.has(node)) continue;
      const component = [node];
      seen.add(node);
      for (const item of component) {
        for (const neighbor of [...item.above, ...item.below]) {
          if (seen.has(neighbor)) continue;
          seen.add(neighbor);
          component.push(neighbor);
        }
      }
      components.push(component);
    }
    components.sort((a, b) => b.length - a.length);

    let cursor = 0;
    for (const component of components) {
      // Rank from the sinks so prerequisite arrows still point up.
      const remaining = new Map(component.map(node => [node, node.above.length]));
      const ready = component.filter(node => !node.above.length);
      for (const target of ready) {
        for (const source of target.below) {
          source.rank = Math.max(source.rank, target.rank + 1);
          remaining.set(source, remaining.get(source) - 1);
          if (!remaining.get(source)) ready.push(source);
        }
      }

      const rows = [];
      for (const node of component) {
        (rows[node.rank] ||= []).push(node);
        node.up = [];
        node.down = [];
      }

      // A long edge gets its own place in each row it passes through.
      for (const edge of edges) {
        if (edge.redundant || !remaining.has(edge.source)) continue;
        let from = edge.source;
        for (let rank = from.rank - 1; rank > edge.target.rank; rank--) {
          const lane = {width: 0, rank, up: [], down: [from]};
          (rows[rank] ||= []).push(lane);
          edge.lanes.push(lane);
          from.up.push(lane);
          from = lane;
        }
        if (from.rank === edge.target.rank + 1) {
          from.up.push(edge.target);
          edge.target.down.push(from);
        }
      }

      const indexRow = row => row.forEach((item, index) => { item.order = index; });
      rows.forEach(indexRow);
      function countCrossings() {
        let total = 0;
        for (const row of rows) {
          if (!row) continue;
          // Count inversions between ports on neighboring rows. Shared endpoints do not count.
          const ends = row.flatMap(item => item.up.map(next => next.order).sort((a, b) => a - b));
          const counts = new Array((rows[row[0].rank - 1]?.length || 0) + 1).fill(0);
          ends.forEach((end, index) => {
            let before = 0;
            for (let slot = end + 1; slot > 0; slot -= slot & -slot) before += counts[slot];
            total += index - before;
            for (let slot = end + 1; slot < counts.length; slot += slot & -slot) counts[slot]++;
          });
        }
        return total;
      }

      let best = rows.map(row => [...row]);
      let fewest = countCrossings();
      for (let pass = 0; pass < 8; pass++) {
        const upward = pass % 2 === 0;
        for (const row of upward ? [...rows].reverse() : rows) {
          if (!row) continue;
          const desired = new Map(row.map(item => {
            const neighbors = upward ? item.down : item.up;
            return [item, neighbors.length
              ? neighbors.reduce((sum, n) => sum + n.order, 0) / neighbors.length
              : item.order];
          }));
          row.sort((a, b) => desired.get(a) - desired.get(b));
          indexRow(row);
        }
        const crossings = countCrossings();
        if (crossings < fewest || (pass === 0 && crossings === fewest)) {
          fewest = crossings;
          best = rows.map(row => [...row]);
        }
      }

      // Keep the chosen order while moving rows towards their neighbors. This
      // uses the mean displacement of each cluster of nodes that touch.
      function placeRow(row, desired) {
        const blocks = [];
        let offset = 0, previousWidth = 0;
        for (const item of row) {
          offset += previousWidth / 2 + item.width / 2 + nodeGap;
          const center = desired(item) - offset;
          const block = {items: [{item, offset}], sum: center, center};
          previousWidth = item.width;
          while (blocks.length && blocks.at(-1).center > block.center) {
            const left = blocks.pop();
            block.items = left.items.concat(block.items);
            block.sum += left.sum;
            block.center = block.sum / block.items.length;
          }
          blocks.push(block);
        }
        for (const block of blocks) {
          for (const {item, offset} of block.items) {
            item.x = block.center + offset;
          }
        }
      }

      best.forEach(row => {
        const width = row.reduce((sum, item) => sum + item.width + nodeGap, -nodeGap);
        let x = -width / 2;
        placeRow(row, item => {
          const center = x + item.width / 2;
          x += item.width + nodeGap;
          return center;
        });
      });
      for (let pass = 0; pass < 6; pass++) {
        const upward = pass % 2 === 0;
        for (const row of upward ? [...best].reverse() : best) {
          if (!row) continue;
          placeRow(row, item => {
            const neighbors = upward ? item.down : item.up;
            return neighbors.length ? neighbors.reduce((sum, n) => sum + n.x, 0) / neighbors.length : item.x;
          });
        }
      }

      let bottom = -nodeHeight / 2 - rowGap;
      best.forEach(row => {
        const halfHeight = Math.max(nodeHeight, ...row.map(item => item.height || 0)) / 2;
        const y = bottom + rowGap + halfHeight;
        for (const item of row) {
          item.y = y;
          if (!item.height) item.clearance = halfHeight + 5;
        }
        bottom = y + halfHeight;
      });

      const occupied = best.flat();
      const left = Math.min(...occupied.map(item => item.x - item.width / 2));
      const right = Math.max(...occupied.map(item => item.x + item.width / 2));
      occupied.forEach(item => { item.x += cursor - left; });
      cursor += right - left + 130;
    }

    const center = (cursor - 130) / 2;
    nodes.forEach(node => { node.x -= center; });
    edges.forEach(edge => edge.lanes.forEach(lane => { lane.x -= center; }));
    return {nodes, edges};
  }

  function portPosition(node, side, offset = 0) {
    switch (side) {
      case 'top': return {x: node.x + offset, y: node.y - node.height / 2};
      case 'bottom': return {x: node.x + offset, y: node.y + node.height / 2};
      case 'left': return {x: node.x - node.width / 2, y: node.y + offset};
      case 'right': return {x: node.x + node.width / 2, y: node.y + offset};
    }
  }

  function sideTowards(node, point) {
    const dx = point.x - node.x;
    const dy = point.y - node.y;
    if (Math.abs(dy) < node.height / 2 && Math.abs(dx) > node.width / 2) return dx < 0 ? 'left' : 'right';
    return dy <= 0 ? 'top' : 'bottom';
  }

  function bounds(node, padding = 0) {
    return {
      left: node.x - node.width / 2 - padding, right: node.x + node.width / 2 + padding,
      top: node.y - node.height / 2 - padding, bottom: node.y + node.height / 2 + padding,
    };
  }

  function canPlace(nodes, moves) {
    for (const [node, point] of moves) {
      if (!Number.isFinite(point.x) || !Number.isFinite(point.y)) return false;
      for (const other of nodes) {
        if (node === other) continue;
        const otherPoint = moves.get(other) || other;
        if (Math.abs(point.x - otherPoint.x) < (node.width + other.width) / 2 + 8 &&
            Math.abs(point.y - otherPoint.y) < (node.height + other.height) / 2 + 8) return false;
      }
    }
    return true;
  }

  function crossesBox(a, b, box) {
    // Clip the segment to the open interior. Touching a corner is allowed.
    let from = 0;
    let to = 1;
    for (const [axis, low, high] of [['x', box.left + 0.01, box.right - 0.01],
                                     ['y', box.top + 0.01, box.bottom - 0.01]]) {
      const delta = b[axis] - a[axis];
      if (!delta) {
        if (a[axis] < low || a[axis] > high) return false;
      } else {
        const first = (low - a[axis]) / delta;
        const last = (high - a[axis]) / delta;
        from = Math.max(from, Math.min(first, last));
        to = Math.min(to, Math.max(first, last));
        if (from > to) return false;
      }
    }
    return true;
  }

  function inside(point, box) {
    return point.x > box.left && point.x < box.right && point.y > box.top && point.y < box.bottom;
  }

  function detour(start, end, boxes) {
    const clear = (a, b) => !boxes.some(box => crossesBox(a, b, box));
    if (clear(start, end)) return [end];

    // Look for the shortest visible route through nearby obstacle corners.
    const nearby = boxes.filter(box =>
      box.right >= Math.min(start.x, end.x) - nodeWidth && box.left <= Math.max(start.x, end.x) + nodeWidth &&
      box.bottom >= Math.min(start.y, end.y) - nodeHeight - rowGap &&
      box.top <= Math.max(start.y, end.y) + nodeHeight + rowGap);
    const points = [start, end, ...nearby.flatMap(box => [
      {x: box.left, y: box.top}, {x: box.right, y: box.top},
      {x: box.left, y: box.bottom}, {x: box.right, y: box.bottom},
    ]).filter(point => !boxes.some(box => inside(point, box)))];
    const distance = points.map(() => Infinity);
    const previous = points.map(() => -1);
    const visited = new Set();
    distance[0] = 0;
    while (visited.size < points.length) {
      let current = -1;
      for (let i = 0; i < points.length; i++) {
        if (!visited.has(i) && distance[i] < (distance[current] ?? Infinity)) current = i;
      }
      if (current === -1 || current === 1) break;
      visited.add(current);
      for (let i = 1; i < points.length; i++) {
        if (i === current || visited.has(i)) continue;
        const length = distance[current] + Math.hypot(points[current].x - points[i].x, points[current].y - points[i].y) + 6;
        if (length < distance[i] && clear(points[current], points[i])) {
          distance[i] = length;
          previous[i] = current;
        }
      }
    }
    if (previous[1] === -1) return [end];
    const path = [];
    for (let i = 1; i > 0; i = previous[i]) path.push(points[i]);
    return path.reverse();
  }

  function route(nodes, edges) {
    const portGroups = new Map();
    const obstacles = nodes.map(node => ({node, box: bounds(node, 3)}));
    const endpoints = new Map();
    for (const edge of edges) {
      const guide = edge.waypoints?.length
        ? edge.waypoints
        : edge.lanes.flatMap(point => [
            {x: point.x, y: point.y + point.clearance},
            {x: point.x, y: point.y - point.clearance},
          ]);
      const ports = [];
      for (const [index, node, neighbor, side] of [
        [0, edge.source, guide[0] || edge.target, edge.sourcePort],
        [1, edge.target, guide.at(-1) || edge.source, edge.targetPort],
      ]) {
        const entry = {node, neighbor, side: side || sideTowards(node, neighbor)};
        const key = node.id + ':' + entry.side;
        if (!portGroups.has(key)) portGroups.set(key, []);
        portGroups.get(key).push(entry);
        ports[index] = entry;
      }
      endpoints.set(edge, {ports, guide});
    }

    for (const group of portGroups.values()) {
      const {node, side} = group[0];
      const vertical = side === 'top' || side === 'bottom';
      const axis = vertical ? 'x' : 'y';
      const extent = (vertical ? node.width : node.height) - 22;
      group.sort((a, b) => a.neighbor[axis] - b.neighbor[axis]);
      group.forEach((entry, index) => {
        const offset = (index - (group.length - 1) / 2) * Math.min(18, extent / Math.max(1, group.length - 1));
        entry.point = portPosition(node, side, offset);
      });
    }

    for (const [edge, {ports, guide}] of endpoints) {
      const [start, end] = ports.map(port => port.point);
      const boxes = obstacles.filter(({node}) => node !== edge.source && node !== edge.target).map(({box}) => box);
      const safeGuide = guide.filter(point => !boxes.some(box => inside(point, box)));
      const points = [start];
      for (const point of [...safeGuide, end]) {
        points.push(...detour(points.at(-1), point, boxes));
      }
      edge.points = points;
      edge.path = points.map(({x, y}, index) => `${index ? 'L' : 'M'}${x},${y}`).join(' ');
    }
  }

  return {arrange, route, canPlace, portPosition, nodeWidth};
})();
