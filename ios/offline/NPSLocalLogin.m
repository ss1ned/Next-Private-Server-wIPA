#import <Foundation/Foundation.h>

@protocol NPSGameKeyChain <NSObject>
- (BOOL)keyExists:(NSString *)key;
@end

@protocol NPSGameSecurity <NSObject>
+ (id<NPSGameSecurity>)getInstance;
- (id<NPSGameKeyChain>)keychain;
- (void)addNewKeyToChain:(NSString *)key
                  label:(NSString *)label
            description:(NSString *)description
                service:(NSString *)service
                comment:(NSString *)comment
               withData:(NSDictionary<NSString *, NSString *> *)data;
@end

static NSString *const NPSLocalUser = @"NPSiOSLocal";

static NSString *NPSLocalPassword(NSString *directory) {
    NSString *accountPath = [directory stringByAppendingPathComponent:@"Accounts.json"];
    NSData *saved = [NSData dataWithContentsOfFile:accountPath];
    id accounts = saved == nil ? nil : [NSJSONSerialization JSONObjectWithData:saved options:0 error:nil];
    if ([accounts isKindOfClass:NSArray.class]) {
        for (id entry in accounts) {
            if ([entry isKindOfClass:NSDictionary.class] && [entry[@"username"] isEqual:NPSLocalUser]) {
                NSString *password = entry[@"password"];
                if ([password isKindOfClass:NSString.class] && password.length > 0) {
                    return password;
                }
            }
        }
    }
    NSString *passwordPath = [directory stringByAppendingPathComponent:@"local-login"];
    NSString *password = [NSString stringWithContentsOfFile:passwordPath encoding:NSUTF8StringEncoding error:nil];
    if (password.length > 0) {
        return password;
    }
    password = NSUUID.UUID.UUIDString;
    if (![password writeToFile:passwordPath atomically:YES encoding:NSUTF8StringEncoding error:nil]) {
        return nil;
    }
    return password;
}

NSString *NPSPrepareLocalLogin(NSString *directory) {
    if (![NSFileManager.defaultManager createDirectoryAtPath:directory
                                 withIntermediateDirectories:YES attributes:nil error:nil]) {
        return nil;
    }
    NSString *password = NPSLocalPassword(directory);
    if (password == nil) {
        return nil;
    }

    Class<NPSGameSecurity> securityClass = NSClassFromString(@"SecurityService");
    id<NPSGameSecurity> security = [securityClass getInstance];
    id<NPSGameKeyChain> keychain = [security keychain];
    if (keychain == nil) {
        NSLog(@"NPS could not find the game's local credential store");
        return password;
    }

    // MSM 5.7.6 loads these two dictionaries before it opens its login menu.
    NSString *service = NSBundle.mainBundle.bundleIdentifier;
    NSString *profileKey = @"user_data";
    NSString *loginKey = @"user_login_auth2";
    if (![keychain keyExists:profileKey]) {
        [security addNewKeyToChain:profileKey label:@"label" description:@"description"
                           service:service comment:@"comment" withData:@{
            @"anon_name": NPSLocalUser,
            @"anon_pass": password,
            @"anon_auth2_converted": @"1",
            @"anon_auth2_verified": @"1",
        }];
    }
    if (![keychain keyExists:loginKey]) {
        [security addNewKeyToChain:loginKey label:@"label" description:@"description"
                           service:service comment:@"comment" withData:@{
            @"login_name": NPSLocalUser,
            @"login_pass": password,
            @"login_type": @"4",
            @"auto_login": @"1",
            @"logged_out": @"0",
        }];
    }
    return password;
}
