// Private to the macOS class generator in the SDL embedding fork.
#ifndef SDL_objc_h_
#define SDL_objc_h_

#include "SDL_internal.h"
#import <Foundation/Foundation.h>
#import <objc/runtime.h>

typedef struct
{
    Class cls;
    bool failed;
} SDL_ObjCClassBuilder;

// Each generated factory caches its class with dispatch_once. A UUID also
// covers a later load of a plug-in at a previously used address.
static inline Class SDL_CreatePrivateObjCClass(Class base, const char *name, void (^configure)(SDL_ObjCClassBuilder *))
{
    NSString *suffix = [NSUUID.UUID.UUIDString stringByReplacingOccurrencesOfString:@"-" withString:@"_"];
    NSString *unique = [NSString stringWithFormat:@"%s_%@", name, suffix];
    Class cls = objc_allocateClassPair(base, unique.UTF8String, 0);
    if (!cls) {
        return Nil;
    }
    SDL_ObjCClassBuilder builder = { cls, false };
    configure(&builder);
    if (builder.failed) {
        objc_disposeClassPair(cls);
        return Nil;
    }
    objc_registerClassPair(cls);
    return cls;
}

static inline void SDL_AddObjCMethod(SDL_ObjCClassBuilder *builder, bool class_method, SEL sel, IMP imp,
                                     const char *const *types, size_t count)
{
    // Use Clang's @encode for the target ABI. Include the implicit self and
    // _cmd arguments. The runtime does not require byte offsets.
    NSMutableString *encoding = [NSMutableString stringWithUTF8String:types[0]];
    [encoding appendString:@"@:"];
    for (size_t i = 1; i < count; ++i) {
        [encoding appendString:[NSString stringWithUTF8String:types[i]]];
    }
    Class target = class_method ? object_getClass(builder->cls) : builder->cls;
    if (!class_addMethod(target, sel, imp, encoding.UTF8String)) {
        builder->failed = true;
    }
}

#endif // SDL_objc_h_
