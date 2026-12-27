#import <UIKit/UIKit.h>
#import <Foundation/Foundation.h>

@interface WitnessDelegate : UIResponder <UIApplicationDelegate>
@property(strong, nonatomic) UIWindow *window;
@end
@implementation WitnessDelegate
- (BOOL)application:(UIApplication *)application didFinishLaunchingWithOptions:(NSDictionary *)options {
    NSURL *documents = [NSFileManager.defaultManager URLsForDirectory:NSDocumentDirectory inDomains:NSUserDomainMask].firstObject;
    NSURL *file = [documents URLByAppendingPathComponent:@"state.json"];
    NSData *previous = [NSData dataWithContentsOfURL:file];
    NSUInteger counter = 1;
    if ([NSFileManager.defaultManager fileExistsAtPath:file.path]) {
        if (!previous) return NO;
        NSDictionary *old = [NSJSONSerialization JSONObjectWithData:previous options:0 error:nil];
        if (![old isKindOfClass:NSDictionary.class] || ![old[@"schema"] isEqual:@1] ||
            ![old[@"mission"] isEqual:@"synthetic"] || ![old[@"counter"] isKindOfClass:NSNumber.class]) return NO;
        counter = [old[@"counter"] unsignedIntegerValue] + 1;
    }
    NSString *state = [NSString stringWithFormat:@"{\"schema\":1,\"counter\":%lu,\"mission\":\"synthetic\"}\n", (unsigned long)counter];
    NSError *error = nil;
    if (![state writeToURL:file atomically:YES encoding:NSUTF8StringEncoding error:&error]) return NO;
    UIViewController *vc = [[UIViewController alloc] init];
    vc.view.backgroundColor = UIColor.systemBackgroundColor;
    UILabel *label = [[UILabel alloc] init];
    label.text = [NSString stringWithFormat:@"Native witness — activation %lu", (unsigned long)counter];
    label.numberOfLines = 0;
    label.textAlignment = NSTextAlignmentCenter;
    label.translatesAutoresizingMaskIntoConstraints = NO;
    label.textColor = UIColor.labelColor;
    [vc.view addSubview:label];
    [NSLayoutConstraint activateConstraints:@[
        [label.centerXAnchor constraintEqualToAnchor:vc.view.centerXAnchor],
        [label.centerYAnchor constraintEqualToAnchor:vc.view.centerYAnchor],
        [label.widthAnchor constraintLessThanOrEqualToAnchor:vc.view.widthAnchor multiplier:0.9]
    ]];
    self.window = [[UIWindow alloc] initWithFrame:UIScreen.mainScreen.bounds];
    self.window.rootViewController = vc;
    [self.window makeKeyAndVisible];
    return YES;
}
@end

int main(int argc, char **argv) {
    @autoreleasepool {
        return UIApplicationMain(argc, argv, nil, NSStringFromClass(WitnessDelegate.class));
    }
}
