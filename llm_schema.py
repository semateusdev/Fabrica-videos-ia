"""Check the JSON Schema subset used by the saved historical prompts."""
def validate(value, schema, path='$'):
    errors=[]
    kind=schema.get('type')
    types={'object':dict,'array':list,'string':str,'integer':int,'number':(int,float),'boolean':bool}
    if kind in types and (not isinstance(value,types[kind]) or (kind in ('integer','number') and isinstance(value,bool))):
        return [path+': expected '+kind]
    if 'enum' in schema and value not in schema['enum']: errors.append(path+': not in enum')
    if isinstance(value,dict):
        for key in schema.get('required',[]):
            if key not in value: errors.append(path+': missing '+key)
        for key, child in schema.get('properties',{}).items():
            if key in value: errors.extend(validate(value[key],child,path+'.'+key))
        if schema.get('additionalProperties') is False:
            for key in value.keys()-schema.get('properties',{}).keys(): errors.append(path+': unexpected '+key)
    if isinstance(value,list):
        if len(value)<schema.get('minItems',0): errors.append(path+': too few items')
        if len(value)>schema.get('maxItems',float('inf')): errors.append(path+': too many items')
        for i,item in enumerate(value): errors.extend(validate(item,schema.get('items',{}),f'{path}[{i}]'))
    return errors
