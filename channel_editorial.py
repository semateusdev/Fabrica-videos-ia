"""Channel preferences passed as data beneath mandatory planner instructions."""

FIELDS = ('theme', 'audience', 'objectives', 'categories', 'narrative_tone', 'storytelling_style',
          'editorial_instructions', 'visual_instructions', 'negative_instructions', 'required_elements',
          'prohibited_elements', 'character_description', 'character_consistency')


def preferences(snapshot):
    if not isinstance(snapshot, dict):
        return {}
    return {key:snapshot[key] for key in FIELDS if snapshot.get(key)}
