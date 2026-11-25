# Step 7 Known Issues

## Status

Open. These issues were found while preparing Step 7 Scene Facts showcase videos. They affect actor-role validity and the rendering of projection evidence. Do not use an automatically selected Step 7 showcase record without manual visual review.

## 1. Incorrect `lead_actor` assignment

### Observed examples

| Clip | Keyframe | Track | Observed conflict |
|---|---:|---:|---|
| `test_clip_002` | 2 | `0` | Actor is visually difficult to associate with the claimed lead role; actor is far away and the scene quality is `unknown`. |
| `test_clip_454` | 9 | `331` | Actor is labeled `LEAD` while `lane_direction_relation` is `opposing`; the actor is a very close lateral vehicle. |
| `test_clip_975` | 4 | `12` | Actor is labeled `LEAD` but is a very close `front_left` lateral actor at about 2.4 m. |

### Symptoms

- An actor with `lane_direction_relation = opposing` can be selected as `lead_actor`.
- A very close lateral actor can be selected as `lead_actor`.
- An actor unrelated to the Ego travel corridor can be selected as `lead_actor`.
- A role marked `usable` can still be semantically inconsistent with lane relation and direction relation.

### Required role-selection constraints

A `lead_actor` candidate should satisfy all of the following:

```text
relative_x_m > 0
ego_lane_relation in {same, successor, natural_continuation}
lane_direction_relation == same_direction
lane_match_status == matched
```

The following conditions should reject a `lead_actor` candidate:

```text
ego_lane_relation == unrelated
lane_direction_relation == opposing
lane_match_status == unmatched
```

Very close lateral actors should not be treated as lead actors solely because their relative position contains `front_left` or `front_right`.

## 2. Projection box rendering does not respect letterboxing

### Symptom

The showcase tool scales projection coordinates directly from the source resolution to a `670 x 450` pane. The camera image is actually aspect-ratio preserving and centered in the pane, so the rendered image can contain vertical or horizontal padding. Ignoring the padding shifts the displayed box.

### Required mapping

```python
scale = min(pane_width / source_width, pane_height / source_height)
display_width = source_width * scale
display_height = source_height * scale
offset_x = pane_x + (pane_width - display_width) / 2
offset_y = pane_y + (pane_height - display_height) / 2
screen_u = offset_x + source_u * scale
screen_v = offset_y + source_v * scale
```

Boxes should also be clipped to the rendered image rectangle, not to the whole pane.

## 3. Showcase candidate ranking favored unusably close actors

### Symptom

The first showcase selector favored maximum projected height and visibility. This produced actors at approximately 2.4 to 3.3 m with projected heights of approximately 315 to 479 px. These actors were often cropped at an image edge and were not suitable as clear lead-vehicle examples.

### Revised showcase-only filters

For a clear lead-vehicle example, use:

```text
8 m <= distance_m <= 45 m
50 px <= projected_height_px <= 220 px
maximum_visible_fraction >= 0.70
lane_direction_relation == same_direction
ego_lane_relation in {same, successor, natural_continuation}
scene quality == usable
actor quality == usable
```

The best projection box must not touch the source image boundary. Recommended minimum margin: 24 px from each edge.

## 4. Repair and validation plan

1. Add hard semantic constraints to Step 7 actor-role selection.
2. Add regression tests for opposing, unrelated, unmatched, and close lateral actors.
3. Fix letterbox-aware projection rendering in the audit video.
4. Rebuild Step 7 actor roles and final `scene_facts.jsonl`.
5. Run the complete Step 7 test suite.
6. Audit known failing examples and a stratified sample of lead, left-nearby, and right-nearby actors.
7. Regenerate Step 7 showcase candidates from the rebuilt products.

## Temporary presentation policy

Until the formal Step 7 products are rebuilt, only use a record that passes the strict semantic and visual filters above and has been manually verified against the four synchronized camera views and the real-map BEV.

## 5. Projection Evidence cuboid may be materially oversized

### Confirmed showcase example

| Clip | Keyframe | Track | Camera evidence |
|---|---:|---:|---|
| `test_clip_1071` | 1 | `19` | The projected evidence is centered on the correct lead vehicle, but the formal projected cuboid is substantially wider than the visible vehicle, especially in `front_tele`. The box includes large portions of adjacent vehicles even after letterbox-aware coordinate mapping is applied. |

### Why this is not only a rendering issue

The following checks were already applied in the showcase tool:

```text
- correct source image dimensions
- aspect-ratio-preserving pane scale
- letterbox x/y offsets
- clipping to the rendered image rectangle
```

After those corrections, the formal Projection Evidence still produced a materially oversized box. This indicates that the underlying projected 3D cuboid, actor dimensions, actor pose, calibration, clipping, or projection-envelope construction may be inaccurate or overly conservative.

### Components to inspect

1. Actor 3D dimensions and dimension ordering (`length`, `width`, `height`).
2. Actor pose timestamp and synchronization tolerance relative to the camera frame.
3. Map/base-link/camera coordinate transforms and axis conventions.
4. Camera intrinsic and extrinsic calibration used by Step 7E.
5. Construction and orientation of the 3D cuboid corners.
6. Near-plane clipping and image-boundary clipping.
7. Whether the final 2D evidence uses all projected cuboid corners, including invalid or unstable extrema.
8. Whether `front_tele` uses the correct calibration file and image resolution.

### Required validation

Add regression checks using manually reviewed examples, including `test_clip_1071`, keyframe 1, track 19:

```text
- projected box center should align with the selected vehicle
- projected box should not include adjacent vehicles under normal visibility
- box width and height should be plausible relative to the visible vehicle
- front_wide and front_tele projections should identify the same physical actor
- reported image dimensions must match the source camera image
```

Where reliable 2D labels are unavailable, compare the projected cuboid against a manually reviewed reference rectangle and report width ratio, height ratio, center offset, and IoU. A practical audit warning should trigger when the projected width or height is more than about 1.5 times the reviewed visible extent, or when the center offset exceeds about 10% of image width or height.

### Temporary presentation handling

The Step 7 showcase video may use a clearly documented, centered presentation box derived from the formal Projection Evidence. This presentation box is for visual communication only and must not overwrite or be reported as the formal Step 7E Projection Evidence.

## 6. Direction-insensitive intersection approach and unstable transition state

### Confirmed example

| Clip | Keyframes | Observed sequence |
|---|---:|---|
| `test_clip_1465` | 1–8 | `intersection -> lane_following -> intersection_approach -> lane_following` |

### Visual observation

The complete clip shows the Ego vehicle starting inside an intersection, turning through the junction, and then continuing along the exit road. During the turn, Road Context changes to `lane_following`. After the turn is substantially complete and the Ego vehicle is moving away from the junction, Road Context changes to `intersection_approach`, even though the nearby intersection evidence is not ahead along the Ego travel direction.

### Likely root cause

The current `intersection_approach` decision appears to rely too heavily on unsigned geometric proximity to intersection or wait-line evidence. The decision does not sufficiently constrain the evidence by the Ego travel direction, matched-lane topology, or whether the corresponding wait line has already been passed.

### Required directional and topological constraints

An `intersection_approach` result should require all of the following:

```text
- Ego is matched to a valid current lane.
- The intersection is reachable through the forward successor corridor.
- The directed lane-route distance to the intersection is positive.
- The lane heading toward the intersection is consistent with Ego yaw.
- The relevant wait line is ahead of Ego and has not already been crossed.
- The directed distance is within the configured approach horizon.
```

Evidence should be rejected when any of the following is true:

```text
- the wait line or intersection is behind Ego
- the intersection belongs only to a predecessor or unrelated lane
- the heading to the evidence is inconsistent with current travel direction
- the Ego vehicle has already exited the associated intersection corridor
```

### Recommended implementation

Replace nearest Euclidean distance with a forward, topology-aware route distance:

```text
current lane remaining arc length
+ forward successor-lane arc lengths
+ distance to the relevant wait line or intersection entry
```

Add a heading-consistency check between Ego yaw and the matched-lane direction toward the candidate intersection. A 45–60 degree initial tolerance is reasonable for audit testing, but the final threshold should be calibrated using reviewed clips.

### Transition stability

The sequence in `test_clip_1465` also indicates insufficient state continuity around intersection entry and exit. If no new `intersection_exit` class is introduced, apply hysteresis:

```text
enter intersection:
  inside intersection lane/polygon or within the entry threshold

exit intersection:
  relevant wait line has been crossed
  and Ego has advanced 8–12 m along an exit successor lane
  and current lane is no longer part of the intersection topology
```

This should prevent the invalid transition:

```text
intersection -> lane_following -> intersection_approach
```

for the same junction after the Ego vehicle has already turned through it.

### Required regression tests

1. `test_clip_1465`, keyframes 4–7: the completed turn must not be followed by `intersection_approach` for the junction behind Ego.
2. A wait line that is close in Euclidean distance but behind Ego must not trigger `intersection_approach`.
3. A nearby intersection on an unrelated or predecessor lane must not trigger `intersection_approach`.
4. A forward reachable intersection with consistent heading and positive route distance must still trigger `intersection_approach`.
5. Intersection exit must remain stable until Ego is established on the exit successor lane.
