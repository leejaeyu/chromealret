from __future__ import annotations

from app.models import Change, MenuItem


class DiffEngine:
    def compare(self, old: list[MenuItem], new: list[MenuItem]) -> list[Change]:
        if not old:  # Baseline is intentionally silent.
            return []
        old_by_id, new_by_id = {item.identity_key: item for item in old}, {item.identity_key: item for item in new}
        changes: list[Change] = []
        for key in old_by_id.keys() & new_by_id.keys():
            before, after = old_by_id[key], new_by_id[key]
            if before.normalized_name != after.normalized_name:
                changes.append(Change("RENAMED_MENU", key, before, after))
            elif before.parent_identifier != after.parent_identifier or before.position != after.position:
                changes.append(Change("MOVED_MENU", key, before, after))
        removed = [old_by_id[key] for key in old_by_id.keys() - new_by_id.keys()]
        additions = [new_by_id[key] for key in new_by_id.keys() - old_by_id.keys()]
        # Preserve identity through URL changes when name/parent remains unique.
        paired_old: set[str] = set()
        paired_new: set[str] = set()
        for before in removed:
            candidates = [after for after in additions if after.normalized_name == before.normalized_name and after.parent_identifier == before.parent_identifier]
            if len(candidates) == 1:
                after = candidates[0]
                changes.append(Change("URL_CHANGED", before.identity_key, before, after))
                paired_old.add(before.identity_key); paired_new.add(after.identity_key)
        # If both the label and URL changed, preserve the position/parent
        # candidate as an explicit uncertain change instead of emitting a
        # misleading NEW_MENU plus REMOVED_MENU pair.
        for before in removed:
            if before.identity_key in paired_old:
                continue
            candidates = [after for after in additions
                          if after.identity_key not in paired_new
                          and after.parent_identifier == before.parent_identifier
                          and after.depth == before.depth
                          and after.position == before.position]
            if len(candidates) == 1:
                after = candidates[0]
                changes.append(Change("UNCONFIRMED_CHANGE", before.identity_key, before, after))
                paired_old.add(before.identity_key); paired_new.add(after.identity_key)
        changes.extend(Change("REMOVED_MENU", item.identity_key, item, None) for item in removed if item.identity_key not in paired_old)
        changes.extend(Change("NEW_MENU", item.identity_key, None, item) for item in additions if item.identity_key not in paired_new)
        return changes
