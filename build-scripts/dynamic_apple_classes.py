"""Generate private macOS classes for the SDL embedding fork.

Keep SDL's interfaces for type checking. Turn each implementation into typed
IMPs and a lazy class factory. This only handles the declaration forms used
in these files, not arbitrary Objective-C.
"""
from pathlib import Path
import re
import sys
from textwrap import indent


# Skip comments and quoted text when qualifying accesses to implicit ivars.
LITERALS = r'//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\''


def super_call(base, result, selector, args):
    # ARC's init convention applies both to our IMP and to its super call.
    receiver = 'id'
    if selector.startswith('init'):
        result = 'id __attribute__((ns_returns_retained))'
        receiver += ' __attribute__((ns_consumed))'
    types = ', '.join([receiver, 'SEL', *[t for t, _ in args]])
    values = ', '.join(['self', f'@selector({selector})', *[v for _, v in args]])
    lookup = f'class_getMethodImplementation([{base} class], @selector({selector}))'
    return f'(({result} (*)({types})){lookup})({values})'


def implement(match, interfaces):
    name, body = match.groups()
    base, protocols, interface = interfaces[name]
    declarations, functions, setup = [], [], []
    fields, ivars = [], []
    state = f'{name}_state'
    access = f'{name}_vars'
    for protocol in re.findall(r'\w+', protocols or ''):
        setup.append(f'class_addProtocol(c->cls, @protocol({protocol}));')

    # The explicit ivars and synthesized property storage live in one
    # zero-filled struct. ARC still manages strong and weak assignments.
    raw = re.search(r'\{([^{}]*)\}', interface)
    if raw:
        contents = re.sub(r'/\*.*?\*/|//[^\n]*|@public', '', raw[1], flags=re.S)
        fields.append(contents)
        for field in contents.split(';'):
            if field.strip():
                ivars.extend(re.search(r'(\w+)\s*$', v)[1] for v in field.split(','))

    def method(result, selector, args, code, kind='-', availability=''):
        suffix = selector.replace(':', '_')
        fn = f'{name}_{suffix}'
        receiver = 'Class' if kind == '+' else f'{name} *'
        returns = result
        if selector.startswith('init'):
            receiver += ' __attribute__((ns_consumed))'
            returns += ' __attribute__((ns_returns_retained))'
        if selector == 'dealloc':
            receiver += ' __unsafe_unretained'
        params = ', '.join([receiver + ' self', 'SEL _cmd', *[t + ' ' + v for t, v in args]])
        functions.append(f'static {returns} {fn}({params}){availability} {{\n{code.strip(chr(10))}\n}}')
        class_method = 'true' if kind == '+' else 'false'
        encodings = ', '.join(f'@encode({t})' for t in [result, *[t for t, _ in args]])
        setup.append(f'SDL_AddObjCMethod(c, {class_method}, sel_registerName("{selector}"), (IMP){fn}, '
                     f'(const char*[]){{{encodings}}}, {len(args) + 1});')

    for line in interface.splitlines():
        line = line.strip()
        if line.startswith(('#ifdef ', '#endif')):
            for section in fields, functions, setup:
                section.append(line)
        if not line.startswith('@property') or 'readonly' in line:
            continue
        prop = re.fullmatch(r'@property(?:\([^)]*\))?\s*(.+?)(\w+)\s*(?:API_AVAILABLE\(.*\))?;.*', line)
        if not prop or 'copy' in line or 'weak' in line:
            raise ValueError(f'Unsupported SDL property: {line}')
        typ, key = prop[1].strip(), prop[2]
        ivars.append('_' + key)
        fields.append(f'{typ} _{key};')
        member = f'{access}(self)->_{key}'
        method(typ, key, [], f'    return {member};')
        method('void', 'set' + key[0].upper() + key[1:] + ':', [(typ, 'value')], f'    {member} = value;')

    def rewrite_method(m):
        _, kind, result, signature, availability, code = m.groups()
        declarations.append(m[0].split('{', 1)[0].strip() + ';')
        result = result.replace('nullable ', '').replace('instancetype', 'id').replace('IBAction', 'void')
        args = []
        selector = signature.strip()
        if ':' in signature:
            parts = re.findall(r'(\w+):\s*\(([^()]+)\)\s*(\w+)', signature)
            if not parts or len(parts) != signature.count(':'):
                raise ValueError(f'Unsupported SDL signature: {signature}')
            selector = ''.join(key + ':' for key, _, _ in parts)
            args = [(t, v) for _, t, v in parts]
        elif not selector.isidentifier():
            raise ValueError(f'Unsupported SDL selector: {selector}')

        def parent(send):
            # All SDL super sends pass through variables, or take no arguments.
            if not re.fullmatch(r'\w+|(?:\w+:\w+\s*)+', send[1]):
                raise ValueError(f'Unsupported SDL super send: {send[0]}')
            parts = re.findall(r'(\w+):(\w+)', send[1])
            sel = ''.join(k + ':' for k, _ in parts) or send[1]
            types = {v: t for t, v in args}
            return super_call(base, result, sel, [(types[v], v) for _, v in parts])

        code = re.sub(r'\[super ([^\]]+)\]', parent, code)

        def qualify(token):
            # The OpenGL ivar 'window' is always explicitly qualified.
            key = token[1]
            if key not in ivars or token[0] == 'window':
                return token[0]
            return f'{access}(self)->{key}'

        if ivars:
            code = re.sub(LITERALS + r'|(?<![.>\w])(?:self->)?(\w+)\b', qualify, code, flags=re.S)
        if selector == 'dealloc':
            code += '\n' + destroy
        method(result, selector, args, code, kind, availability or '')
        return ''

    storage = ''
    destroy = ''
    if ivars:
        storage = f'''
typedef struct {{
{indent(chr(10).join(fields), '    ')}
}} {state};
static ptrdiff_t {name}_offset;
static inline {state} *{access}(__unsafe_unretained id obj) {{
    return ({state} *)((char *)(__bridge void *)obj + {name}_offset);
}}
'''
        setup.insert(0, f'''if (!class_addIvar(c->cls, "_sdlState", sizeof({state}),
    __builtin_ctz(__alignof__({state})), @encode({state}))) {{ c->failed = true; return; }}
{name}_offset = ivar_getOffset(class_getInstanceVariable(c->cls, "_sdlState"));''')
        # Assigning a zero struct runs ARC's strong/weak field cleanup.
        destroy = f'    *{access}(self) = ({state}){{0}};\n'
    destroy += f'    ((void (*)(id, SEL))class_getMethodImplementation([{base} class], _cmd))(self, _cmd);'
    if ivars and not re.search(r'-\s*\(void\)\s*dealloc\b', body):
        method('void', 'dealloc', [], destroy)

    body = re.sub(r'^([ \t]*)([+-])\s*\(([^)]+)\)\s*([^;{}]+?)(\s*API_AVAILABLE\([^\n]+\))?\s*'
                  r'\{(.*?)^\1\}', rewrite_method, body, flags=re.S | re.M)
    body = re.sub(r'^\s*\{\s*\}', '', body)
    if re.search(r'^\s*[+-]\s*\(', body, re.M):
        raise ValueError(f'Unconverted SDL method in {name}')
    # Some .m files define ordinary C functions between Objective-C methods.
    return f'''
@interface {name} (PrivateMethods)
{chr(10).join(declarations)}
@end
{storage}
{body}
{chr(10).join(functions)}
static Class {name}_class(void) {{
    static Class result;
    static dispatch_once_t once;
    dispatch_once(&once, ^{{
        result = SDL_CreatePrivateObjCClass([{base} class], "{name}", ^(SDL_ObjCClassBuilder *c) {{
{indent(chr(10).join(setup), '            ')}
        }});
    }});
    return result;
}}
'''


def patch(path):
    text = path.read_text()
    header = path.with_suffix('.h')
    interfaces = {name: (base, protocols, body) for name, base, protocols, body in
                  re.findall(r'@interface (\w+)\s*:\s*(\w+)(?:\s*<([^>]+)>)?(.*?)@end',
                             text + (header.read_text() if header.exists() else ''), re.S)}
    names = re.findall(r'^@implementation (\w+)', text, re.M)
    declarations = '\n'.join(f'static Class {n}_class(void);' for n in names)
    # A method can refer to a class defined later in the same file. Keep
    # the forward declarations inside the backend's feature guards.
    text = text.replace('@implementation ', declarations + '\n\n@implementation ', 1)
    text = re.sub(r'^@implementation (\w+)(?: : \w+)?\n(.*?)^@end',
                  lambda m: implement(m, interfaces), text, flags=re.S | re.M)
    for name in names:
        text = text.replace('[' + name + ' ', '[' + name + '_class() ')
    # C functions in these three files also access @public ivars directly.
    for obj, cls, field in [('nscontext', 'SDL3OpenGLContext', 'swapInterval'),
                            ('appDelegate', 'SDL3AppDelegate', 'seenFirstActivate'),
                            ('presenter', 'SDL3MessageBoxPresenter', 'clicked')]:
        text = text.replace(f'{obj}->{field}', f'{cls}_vars({obj})->{field}')
    if '@implementation' in text:
        raise ValueError(f'Unconverted SDL implementation: {path}')
    return '#import "SDL_objc.h"\n' + text


if __name__ == '__main__':
    src, dst = map(Path, sys.argv[1:])
    result = '// Generated by dynamic_apple_classes.py for the SDL embedding fork.\n' + patch(src)
    if not dst.exists() or dst.read_text() != result:
        dst.write_text(result)
